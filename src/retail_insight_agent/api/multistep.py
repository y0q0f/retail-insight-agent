"""Bounded local task composition using the existing Agent tool contracts."""

import re
from datetime import date

from ..agent.models import Intent, TaskPlan, TaskStep
from ..agent.planning import merge_query
from ..agent.tools import ANALYZE, CHART, DEFINITION, QUERY, REPORT
from ..analysis.models import AnalysisRequest
from ..analysis.service import analysis_scopes
from ..query.language import (
    ALL_YEARS,
    CONCENTRATION,
    DATE,
    EACH,
    GROUP,
    ISO_DATE,
    KNOWLEDGE,
    RANK,
    TOP,
    _filter_slots,
    _groups,
    _metric_matches,
    _next_month,
    _number,
    comparison_periods,
    interpret_query,
    named_periods,
    normalize,
    period_override,
    replace_period_year,
    unsupported_hint,
)
from ..query.models import DimensionFilter, QueryPlan, SortOrder, TimeRange
from .context_patch import FILTER_CLEAR, REGION_REPLY, context_patch

SEPARATE_TOTALS = re.compile(
    r"分别(?:给|报|告诉|是多少)|各(?:自)?(?:卖了多少钱|销售额是多少)"
)


def query_step(step_id: str, plan: QueryPlan) -> TaskStep:
    return TaskStep(
        step_id=step_id,
        tool_name=QUERY,
        arguments=plan.model_dump(mode="json", exclude_none=True),
        purpose="查询指标",
    )


def separate_totals(text, metrics, max_rows) -> TaskPlan | None:
    message = normalize(text)
    if not SEPARATE_TOTALS.search(message) or any(
        marker.search(message) for marker in (EACH, GROUP, RANK, TOP)
    ):
        return None
    query = interpret_query(text, metrics, max_rows).plan
    if query is None or query.dimensions != ["customer_state"]:
        return None
    region = next(
        (item for item in query.filters if item.field == "customer_state"), None
    )
    if region is None or region.operator != "in" or len(region.value) != 2:
        return None
    other_filters = [item for item in query.filters if item.field != "customer_state"]
    steps = [
        query_step(
            f"total_{index}",
            query.model_copy(
                update={
                    "dimensions": [],
                    "filters": [
                        DimensionFilter(
                            field="customer_state", operator="eq", value=state
                        ),
                        *other_filters,
                    ],
                    "order_by": [],
                }
            ),
        )
        for index, state in enumerate(region.value, 1)
    ]
    return TaskPlan(
        task_type="comparison",
        goal="分别检查两个州的总量",
        steps=steps,
        expected_output="各州独立查询结果",
    )


COMPARE = re.compile(
    r"对比|比较|相比|(?:跟|和|与).+比|比.+(?:多|少)|差了多少|基期|贡献|变化|变动|抵消|为什么.+(?:下降|上升)|增幅|降幅"
)
CHART_WORDS = re.compile(
    r"柱状图|条形图|折线图|饼图|占比图|对比图|图表|画|图上|刚才的图|(?:图|图形)[、,和]"
)
REPORT_WORDS = re.compile(r"报告|导出|excel|xlsx|pdf")
LARGEST = re.compile(r"最大(?:的)?(?P<n>[0-9]+|[一二三四五六七八九十百两]+)")
EXTREMES = re.compile(r"(?:增长最多|上涨最多).{0,12}(?:下降最多|降幅最大)")
POSITIVE_RANK = re.compile(r"增长的?贡献最大|正向贡献")


def _separate_periods(message, metrics, max_rows):
    tokens = named_periods(message)
    if len(tokens) != 2 or not re.search(r"分别|各是|各自", message):
        return None
    first, second = tokens
    if not re.fullmatch(
        r"和|与|及|以及|、|,|，", message[first.end() : second.start()]
    ):
        return None
    periods = comparison_periods(message)
    text = message[: first.end()] + message[second.end() :]
    query = interpret_query(
        re.sub(r"分别|各自", "", text), metrics, max_rows, delivery=True
    ).plan
    if query is None:
        return None
    return TaskPlan(
        task_type="comparison",
        goal="分别查询明确指定的期间",
        steps=[
            query_step(
                f"period_{index}", query.model_copy(update={"time_range": period})
            )
            for index, period in enumerate(periods, 1)
        ],
        expected_output="每期独立指标或排名",
    )


def _metric_rank_comparison(message, metrics, max_rows):
    sales, orders = "item_sales_amount", "completed_order_count"
    if (
        not re.search(r"是否也是|两项排名", message)
        or not {sales, orders} <= metrics.keys()
    ):
        return None
    year = named_periods(message)
    if len(year) != 1:
        raise ValueError("请注明要比较排名的一个期间。")
    plan = interpret_query(year[0][0] + "按买家州商品销售额", metrics, max_rows).plan
    if plan is None:
        return None
    return TaskPlan(
        task_type="comparison",
        goal="在同一期间内比较州销售额和订单数排名",
        steps=[
            query_step(
                step,
                plan.model_copy(
                    update={
                        "metric_id": metric,
                        "order_by": [SortOrder(field=metric, direction="desc")],
                    }
                ),
            )
            for step, metric in (("sales_rank", sales), ("orders_rank", orders))
        ],
        expected_output="两项排名及领先州的差异",
    )


def _step(step_id, tool, purpose, arguments, *dependencies):
    return TaskStep(
        step_id=step_id,
        tool_name=tool,
        purpose=purpose,
        arguments=arguments,
        depends_on=list(dependencies),
    )


def _delivery_steps(source, message, chart, reports, *, x=None, y=None):
    if chart:
        fields = {"x_field": x, "y_field": y} if x and y else {}
        for pattern, kind in (
            ("折线图", "line"),
            ("条形图", "horizontal_bar"),
            ("占比图|饼图", "pie"),
        ):
            if re.search(pattern, message):
                fields["kind"] = kind
                break
        yield _step(
            "chart", CHART, "绘制证据图表", {"source_step_id": source, **fields}, source
        )
    if reports:
        formats = []
        if re.search(r"excel|xlsx", message):
            formats.append("xlsx")
        if "pdf" in message:
            formats.append("pdf")
        for fmt in formats or ["xlsx", "pdf"]:
            yield _step(
                fmt,
                REPORT,
                "导出证据报告",
                {"source_step_id": source, "format": fmt},
                source,
            )


def _common_annual_coverage(periods, coverage):
    starts, ends = [], []
    for period in periods:
        first, last = max(period.start, coverage.start), min(period.end, coverage.end)
        if first >= last:
            raise ValueError("至少一个年份没有覆盖记录，无法计算同比。")
        starts.append(date(2000, first.month, first.day))
        ends.append(
            date(2001, 1, 1) if last == period.end else date(2000, last.month, last.day)
        )
    start, end = max(starts), min(ends)
    if start >= end:
        raise ValueError("两个年份没有共同覆盖的月日区间，无法计算同比。")
    return [
        TimeRange(
            start=start.replace(year=period.start.year),
            end=end.replace(year=period.start.year + end.year - 2000),
        )
        for period in periods
    ]


def _contextual_comparison_periods(message: str, previous_range: TimeRange):
    if re.search(r"去年同期|上年同期", message):
        return (
            replace_period_year(previous_range, previous_range.start.year - 1),
            previous_range,
        )
    if re.search(r"上个?月|上月", message):
        if (
            previous_range.start.day != 1
            or previous_range.end != _next_month(previous_range.start)
        ):
            raise ValueError("仅当上一轮为完整自然月时，才支持直接与上个月对比。")
        year, month = (
            (previous_range.start.year - 1, 12)
            if previous_range.start.month == 1
            else (previous_range.start.year, previous_range.start.month - 1)
        )
        return (
            TimeRange(start=date(year, month, 1), end=previous_range.start),
            previous_range,
        )
    tokens = sorted(
        [*DATE.finditer(message), *named_periods(message)],
        key=lambda item: item.start(),
    )
    iso = list(ISO_DATE.finditer(message))
    if len(tokens) == 1 and not iso:
        baseline = period_override(tokens[0][0], previous_range)
    elif len(iso) == 1 and not tokens:
        baseline = period_override(iso[0][0], previous_range)
    else:
        raise ValueError(
            "请注明多期比较的基期和报告期（年份和月份，也可指定季度或全年）。"
        )
    if baseline == previous_range:
        raise ValueError("请提供两个不同的比较期间。")
    return baseline, previous_range


def _comparison(
    message,
    metrics,
    max_rows,
    chart,
    reports,
    dataset_range=None,
    previous=None,
    entities=None,
):
    used_context = False
    try:
        baseline, current = comparison_periods(message)
    except ValueError:
        if previous is None or previous.time_range is None:
            raise
        baseline, current = _contextual_comparison_periods(
            message, previous.time_range
        )
        used_context = True
    if (
        dataset_range
        and "同比" in message
        and all(
            period.start.month == period.end.month == 1
            and period.start.day == period.end.day == 1
            and period.end.year == period.start.year + 1
            for period in (baseline, current)
        )
    ):
        baseline, current = _common_annual_coverage((baseline, current), dataset_range)
    metric_ids = _metric_matches(message, metrics)
    is_overview = bool(re.search(r"经营情况|经营表现", message) and "销售额" in message)
    if re.search(r"订单数量.{0,10}类目.{0,10}卖家", message):
        raise ValueError(
            "订单数量是指标，商品类目和卖家是维度。可以先对比订单数量，或选类目、卖家中的一个拆解销售额贡献。"
        )
    if not metric_ids and used_context and previous is not None:
        metric_ids = {previous.metric_id}
    if len(metric_ids) != 1:
        raise ValueError("请指定要对比的一项业务指标。")
    metric_id = next(iter(metric_ids))
    categories = entities.categories(message) if entities is not None else None
    filters, multi_state = _filter_slots(message, resolved_categories=categories)
    if multi_state:
        raise ValueError("请确认两期匹配的州和筛选范围，再进行对比或贡献拆解。")
    if used_context and previous is not None and not filters and not FILTER_CLEAR.search(message):
        filters = list(previous.filters)
        if any(
            item.field == "customer_state" and item.operator == "in"
            for item in filters
        ):
            raise ValueError("请确认两期匹配的单一买家州或全国范围，再进行对比或贡献拆解。")
    dimensions = _groups(message, False, False)
    dual = bool(is_overview and re.search(r"各州.{0,6}(?:类目|类别)", message)) or bool(
        re.search(r"分别", message) and "州贡献" in message and "类目贡献" in message
    )
    if dual:
        if chart and reports and "excel" in message and "pdf" in message:
            raise ValueError(
                "州和类目可以分别对账，合并到同一份报告暂不支持。请指定要导出的一个贡献维度。"
            )
        dimensions = ["customer_state", "product_category"]
    elif not dimensions:
        if re.search(r"类目.+(?:贡献|变化)|哪些类目|类目在抵消", message):
            dimensions = ["product_category"]
        elif re.search(r"哪些州.+驱动|州.{0,18}(?:驱动|对.{1,18}贡献)|州贡献", message):
            dimensions = ["customer_state"]
        elif (
            used_context
            and previous is not None
            and len(previous.dimensions) == 1
            and previous.dimensions[0] in metrics[metric_id][0].contribution_dimensions
            and re.search(r"贡献|原因|为什么|拆解", message)
            and not re.search(r"不分组|不拆分|总量|合计", message)
        ):
            dimensions = [previous.dimensions[0]]
    if len(dimensions) > 1 and not dual:
        raise ValueError("请指定一个贡献维度：买家州、商品类目或卖家。")
    dimension = dimensions[0] if dimensions else None
    top = TOP.search(message) or LARGEST.search(message)
    top_n = _number(top["n"]) if dimension and top else None
    if top_n is not None and not 1 <= top_n <= min(max_rows, 500):
        raise ValueError("贡献明细数量超过查询上限。")
    request = AnalysisRequest(
        metric_id=metric_id,
        baseline_time_range=baseline,
        current_time_range=current,
        filters=filters,
        dimension=dimension,
        top_n=None
        if EXTREMES.search(message) or POSITIVE_RANK.search(message)
        else top_n,
    )
    if dual:
        return _dual_contribution(metrics, request, dimensions, message, chart, reports)
    return _analysis_task(metrics, request, message, chart, reports)


def _analysis_task(metrics, request, message, chart=False, reports=False):
    scopes = analysis_scopes(metrics, request)
    roles = [
        role
        for role in (
            "baseline_total",
            "baseline_groups",
            "current_total",
            "current_groups",
        )
        if role in scopes
    ]
    steps = []
    if KNOWLEDGE.search(message):
        steps.append(
            _step(
                "definition",
                DEFINITION,
                "说明指标口径",
                {"metric_id": request.metric_id},
            )
        )
    steps.extend(query_step(role, scopes[role]) for role in roles)
    steps.append(
        _step(
            "analysis",
            ANALYZE,
            "计算两期差值、变化率及可对账贡献",
            request.model_dump(mode="json", exclude_none=True)
            | {"query_refs": {role: role for role in roles}},
            *roles,
        )
    )
    grouped = "baseline_groups" in scopes
    steps.extend(
        _delivery_steps(
            "analysis",
            message,
            chart,
            reports,
            x="member" if grouped else "period",
            y=("contribution_rate" if "贡献率" in message else "delta")
            if grouped
            else "value",
        )
    )
    return TaskPlan(
        task_type="attribution" if request.dimension else "comparison",
        goal="对比两个业务期间",
        steps=steps,
        expected_output="两期指标、差值和证据",
    )


def _dual_contribution(
    metrics, request, dimensions, message="", chart=False, reports=False
):
    query_steps, analyses = {}, []
    for dimension in dimensions:
        item = request.model_copy(update={"dimension": dimension})
        scopes = analysis_scopes(metrics, item)
        if "baseline_groups" not in scopes:
            raise ValueError("这个指标无法在州和类目两个维度都进行贡献对账。")
        refs = {
            role: f"{dimension}_{role}" if role.endswith("_groups") else role
            for role in scopes
        }
        for role, plan in scopes.items():
            query_steps.setdefault(refs[role], query_step(refs[role], plan))
        analyses.append(
            _step(
                f"analysis_{dimension}",
                ANALYZE,
                "独立计算并对账",
                item.model_dump(mode="json", exclude_none=True) | {"query_refs": refs},
                *refs.values(),
            )
        )
    deliveries = list(_delivery_steps(analyses[0].step_id, message, chart, reports))
    for step in deliveries:
        if step.tool_name == REPORT:
            step.arguments.update(
                additional_source_step_ids=[analyses[1].step_id], include_chart=chart
            )
            step.depends_on.append(analyses[1].step_id)
    return TaskPlan(
        task_type="attribution",
        goal="按买家州与商品类目分别对账",
        steps=[*query_steps.values(), *analyses, *deliveries],
        expected_output="两份贡献明细与对账",
    )


def _operating_report(message, metrics, max_rows):
    core = ("item_sales_amount", "completed_order_count", "item_sales_aov")
    base = interpret_query(
        message + "商品销售额", metrics, max_rows, delivery=True
    ).plan
    if base is None or not set(core) <= metrics.keys():
        raise ValueError("请提供一个明确的经营报告日期范围。")
    ranking = base.model_copy(
        update={
            "dimensions": ["customer_state"],
            "order_by": [SortOrder(field=core[0], direction="desc")],
        }
    )
    totals = [
        query_step(
            metric,
            base.model_copy(
                update={
                    "metric_id": metric,
                    "dimensions": [],
                    "order_by": [],
                    "limit": None,
                }
            ),
        )
        for metric in core
    ]
    deliveries = list(_delivery_steps("state_ranking", message, True, True))
    for step in deliveries:
        if step.tool_name == REPORT:
            step.arguments.update(
                additional_source_step_ids=list(core), include_chart=True
            )
            step.depends_on.extend(core)
    return TaskPlan(
        task_type="report",
        goal="汇总核心指标与买家州销售额排名",
        steps=[*totals, query_step("state_ranking", ranking), *deliveries],
        expected_output="核心指标、州销售额排名、图表和报告",
    )


def composed_task(
    text,
    metrics,
    max_rows,
    *,
    previous=None,
    previous_analysis=None,
    dataset_range=None,
    allow_separate_totals=True,
    entities=None,
) -> TaskPlan | None:
    message = normalize(text)
    if unsupported_hint(message):
        return None
    if re.search(
        r"另一个窗口|其他会话|跨会话|所有订单|全部订单|未送达|取消订单", message
    ):
        return None
    chart, reports = (
        bool(CHART_WORDS.search(message)),
        bool(REPORT_WORDS.search(message)),
    )
    if previous_analysis:
        request = AnalysisRequest.model_validate(previous_analysis)
        explicit_period = bool(
            named_periods(message) or DATE.search(message) or ISO_DATE.search(message)
        )
        if reports and re.search(r"刚才|上一轮|上次", message) and not explicit_period:
            if _filter_slots(message)[0]:
                raise ValueError(
                    "导出沿用刚才的分析范围。请先用新筛选条件完成分析，再导出。"
                )
            return _analysis_task(metrics, request, message, chart, True)
        if not explicit_period:
            categories = entities.categories(message) if entities is not None else None
            replacements, multiple_states = _filter_slots(
                message, resolved_categories=categories
            )
            dims = _groups(message, False, False)
            metric_ids = _metric_matches(message, metrics)
            clear_state = bool(FILTER_CLEAR.search(message))
            breakdown_follow = bool(
                ("贡献" in message or "拆解" in message or "拆分" in message) and dims
            )
            filter_follow = bool(
                REGION_REPLY.fullmatch(message)
                or clear_state
                or (
                    replacements
                    and (
                        message.startswith(
                            ("只看", "仅看", "只要", "换成", "改成", "改为", "把", "将", "那")
                        )
                        or "换成" in message
                        or "改成" in message
                        or "改为" in message
                    )
                )
            )
            metric_follow = bool(
                len(metric_ids) == 1
                and next(iter(metric_ids)) != request.metric_id
                and (
                    message.startswith(("那", "那么", "再", "换", "改"))
                    or message.endswith(("呢", "看看", "怎么样"))
                )
            )
            if breakdown_follow or filter_follow or metric_follow:
                if multiple_states:
                    raise ValueError("请明确要拆解的单一买家州或全国范围。")
                if breakdown_follow and len(dims) != 1:
                    raise ValueError("请指定一个要拆解的贡献维度。")
                target_metric = (
                    next(iter(metric_ids))
                    if len(metric_ids) == 1
                    else request.metric_id
                )
                target_dim = dims[0] if len(dims) == 1 else request.dimension
                if (
                    not breakdown_follow
                    and target_dim is not None
                    and target_dim
                    not in metrics[target_metric][0].contribution_dimensions
                ):
                    target_dim = None
                if clear_state:
                    next_filters = [
                        item
                        for item in request.filters
                        if item.field != "customer_state"
                    ]
                else:
                    filters = {item.field: item for item in request.filters}
                    filters.update({item.field: item for item in replacements})
                    next_filters = list(filters.values())
                return _analysis_task(
                    metrics,
                    request.model_copy(
                        update={
                            "metric_id": target_metric,
                            "dimension": target_dim,
                            "top_n": None,
                            "filters": next_filters,
                        }
                    ),
                    message,
                    chart,
                    reports,
                )
    if re.search(r"取消率|取消比例", message):
        raise ValueError("订单取消率未纳入当前指标口径，需要全状态订单作为分母。")
    if re.search(r"销量", message) and "销量口径" not in message:
        scope = (
            "也请注明统计期间，或明确查询全历史。"
            if not named_periods(message) and not ALL_YEARS.search(message)
            else ""
        )
        raise ValueError(
            "请确认“销量”指商品件数还是已送达订单数。当前支持已送达去重订单数，商品件数未定义为查询指标。"
            + scope
        )
    if re.search(r"主要来自订单数量|平均订单金额变化", message) and ALL_YEARS.search(
        message
    ):
        if not dataset_range:
            raise ValueError("当前无法确认数仓全历史范围。")
        return TaskPlan(
            task_type="comparison",
            goal="按年分解销售额的订单量与客单价变动",
            steps=[
                query_step(
                    step,
                    QueryPlan(
                        metric_id=metric,
                        dimensions=["order_year"],
                        time_range=dataset_range,
                    ),
                )
                for step, metric in (
                    ("annual_sales", "item_sales_amount"),
                    ("annual_orders", "completed_order_count"),
                )
            ],
            expected_output="相邻年份双因素分解及部分年份提示",
        )
    if re.search(r"原因|因果", message) and re.search(r"下降|增长", message):
        raise ValueError(
            "请指定要对照的基期；当前可按州或类目核对销售额变化贡献，无法由这些数据判定因果。"
        )
    if task := _metric_rank_comparison(message, metrics, max_rows):
        return task
    if re.search(r"哪一年.{0,12}最高.{0,8}哪一年.{0,12}最低", message):
        plan = interpret_query(
            message, metrics, max_rows, dataset_range=dataset_range
        ).plan
        if plan:
            return TaskPlan(
                task_type="comparison",
                goal="找出数据覆盖范围内的年度高低点",
                steps=[
                    query_step(
                        step,
                        plan.model_copy(
                            update={
                                "order_by": [
                                    SortOrder(field=plan.metric_id, direction=order)
                                ],
                                "limit": 1,
                            }
                        ),
                    )
                    for step, order in (
                        ("highest_year", "desc"),
                        ("lowest_year", "asc"),
                    )
                ],
                expected_output="销售额最高与最低的年份及金额",
            )
    if reports and "核心指标" in message and "州" in message and "排名" in message:
        return _operating_report(message, metrics, max_rows)
    if task := _separate_periods(message, metrics, max_rows):
        return task
    single_total = bool(
        re.search(r"一共|合计|加总", message)
        and not re.search(r"比较|对比|相比|同比", message)
    )
    explicit_history = bool(
        ALL_YEARS.search(message) and not re.search(r"比较|对比|同比", message)
    )
    if COMPARE.search(message) and not (
        CONCENTRATION.search(message) or single_total or explicit_history
    ):
        return _comparison(
            message,
            metrics,
            max_rows,
            chart,
            reports,
            dataset_range,
            previous=previous,
            entities=entities,
        )
    if chart or reports:
        request = interpret_query(
            text,
            metrics,
            max_rows,
            delivery=True,
            dataset_range=dataset_range,
            entities=entities,
        )
        plan = request.plan
        if plan is None and previous and re.search(r"刚才|上一轮|上一张", message):
            changes = re.sub(r"^(?:把|将)", "", message)
            if not changes.startswith(("刚才", "上次")):
                changes = "刚才" + changes
            patch = context_patch(
                changes, previous, metrics, max_rows, allow_unchanged=True
            )
            plan = (
                merge_query(
                    previous,
                    patch.plan,
                    Intent(
                        task_type="simple_query",
                        context_mode="follow_up",
                        replace_dimensions=patch.replace_dimensions,
                        replace_filters=patch.replace_filters,
                    ),
                )
                if patch
                else previous
            )
        if plan is None:
            raise ValueError(request.message or "请提供用于图表或报告的指标和时间。")
        steps = [query_step("data", plan)]
        steps.extend(_delivery_steps("data", message, chart, reports))
        return TaskPlan(
            task_type="report",
            goal="交付查询结果",
            steps=steps,
            expected_output="图表或报告及数据证据",
        )
    return separate_totals(text, metrics, max_rows) if allow_separate_totals else None
