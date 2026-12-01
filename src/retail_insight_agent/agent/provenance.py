"""Independently ground model query parameters in session and warehouse evidence."""

import re
from dataclasses import dataclass
from hashlib import sha256

from ..query.entities import EntityDictionary
from ..query.language import (
    ASC,
    DATE,
    ISO_DATE,
    NO_GROUP,
    ORDERS,
    RANK,
    RESTRICT,
    SINGLE,
    STATE,
    STATES,
    TOP,
    MissingQueryGrouping,
    _filter_slots,
    _groups,
    _metric_matches,
    _number,
    _time,
    comparison_periods,
    named_periods,
    normalize,
    period_override,
    query_shape,
    replace_period_year,
    unsupported_hint,
)
from ..query.models import QueryPlan, SortOrder
from ..semantic.registry import COUNT_DISTINCT_FIELDS
from .dialogue import fill_period, pending_scope, period_reply
from .models import AgentIssue, Intent, UnresolvedQuerySemantics
from .planning import short_query_scope

FOLLOW = re.compile(
    r"刚才|上次|上一|同样|沿用|继续|其他条件|换成|改成|改为|改查|其中|^里面|^取消|^去掉|^移除|^重新查|^再|^只看|^仅看|^只要|升序|降序|从低到高|从高到低|呢[？?。!]*$"
)
YEAR_REPLY = re.compile(r"(?:(?:换成|改成|改为|再看))?([0-9]{4})(?:年(?:的)?)?[？?。]*")
TOTAL = re.compile(r"合计|总计|加起来|加总|合并|不分组|不要分组")
CLEAR_FILTERS = re.compile(r"取消(?:所有|全部)筛选|去掉全部筛选|重新查全部")
CLEAR_STATE = re.compile(
    r"(?:取消|去掉|移除)(?:地区|区域|州|买家州)(?:的)?(?:限制|筛选|条件)"
)
CLEAR_RANK = re.compile(r"(?:取消|去掉)排名|重新查全部")


def _reference(message):
    return sha256(normalize(message).encode()).hexdigest()


def _evidence(value, source, message, request_id, **details):
    return {
        "value": value,
        "source": source,
        "source_request_id": request_id,
        "text_sha256": _reference(message),
        "verified": True,
        **details,
    }


def _inherited(value, origin):
    return {
        **origin,
        "value": value,
        "source": "inherited_context",
        "origin_source": origin.get("origin_source", origin["source"]),
        "verified": True,
    }


@dataclass(frozen=True)
class ScopeEvidence:
    plan: QueryPlan
    provenance: dict[str, dict]


def _match_dates(
    text, pending, previous, inherited_date, request_id, *, specific=False
):
    if re.search(
        r"今年|去年|明年|上个?月|下个?月|本月|最近|近[一二三四五六七八九十0-9]+天", text
    ):
        raise AgentIssue(
            "semantic_ambiguity",
            "当前数仓覆盖 2016-09-15 至 2018-08-29 的历史订单，不支持相对时间，请注明具体年份和月份（如 2018 年 7 月）。",
        )
    try:
        year_reply = YEAR_REPLY.fullmatch(text)
        if (
            DATE.search(text) or ISO_DATE.search(text) or named_periods(text)
        ) and not year_reply:
            month = DATE.search(text)
            if inherited_date:
                dates = period_override(text, previous.time_range)
                detail = _evidence(
                    dates.model_dump(mode="json"),
                    "deterministic_derived",
                    text,
                    request_id,
                    rule="explicit_month_in_verified_year"
                    if month and not month["year"]
                    else "explicit_period_override",
                    inherited_from=inherited_date["source_request_id"],
                )
            else:
                dates = _time(text)
                detail = _evidence(
                    dates.model_dump(mode="json"),
                    "explicit_user"
                    if ISO_DATE.search(text)
                    else "deterministic_derived",
                    text,
                    request_id,
                    rule="explicit_date_half_open",
                )
            return dates, detail
        if year := year_reply:
            parts = [*DATE.finditer(pending), *named_periods(pending)]
            if len(parts) == 1 and not (
                parts[0].groupdict().get("year")
                or parts[0].groupdict().get("whole_year")
            ):
                dates = _time(f"{year[1]}年{parts[0][0]}")
                detail = _evidence(
                    dates.model_dump(mode="json"),
                    "deterministic_derived",
                    text,
                    request_id,
                    rule="confirmed_year_for_pending_month"
                    if parts[0].groupdict().get("month")
                    else "confirmed_year_for_pending_period",
                    pending_text_sha256=_reference(pending),
                )
                return dates, detail
            if inherited_date:
                dates = replace_period_year(previous.time_range, int(year[1]))
                detail = _evidence(
                    dates.model_dump(mode="json"),
                    "deterministic_derived",
                    text,
                    request_id,
                    rule="explicit_year_for_verified_period",
                    inherited_from=inherited_date["source_request_id"],
                )
                return dates, detail
    except (ValueError, OverflowError) as error:
        month = DATE.search(text)
        if specific and month and not month["year"] and not inherited_date:
            raise AgentIssue(
                "semantic_ambiguity", "请问要查询哪一年的数据？"
            ) from error
        raise AgentIssue(
            "semantic_ambiguity", "请确认有效的查询日期和起止日期。"
        ) from error
    if inherited_date:
        return previous.time_range, _inherited(
            previous.time_range.model_dump(mode="json"), inherited_date
        )
    raise AgentIssue(
        "semantic_ambiguity", "当前没有可核验或继承的日期，请提供年份和月份。"
    )


def _metrics(text, metrics):
    values = _metric_matches(text, metrics)
    if ORDERS in metrics and re.search(r"送达(?:了)?(?:多少|几)(?:笔|个)?订单", text):
        values.add(ORDERS)
    return values


def _options(text, entities, *, interactive=False):
    unsupported = unsupported_hint(text)
    if unsupported:
        raise AgentIssue("semantic_ambiguity", unsupported)
    if re.search(r"所有订单|全部订单|未送达|取消订单|跨会话|其他会话|另一个窗口", text):
        raise AgentIssue(
            "semantic_ambiguity", "请确认已送达订单口径及当前会话的查询范围。"
        )
    try:
        categories = entities.categories(text)
        filters, multiple_states = _filter_slots(text, resolved_categories=categories)
        if re.search(r"卖家(?:编号|id|代码)", text) and not any(
            item.field == "seller_id" for item in filters
        ):
            raise ValueError("请提供完整的卖家编号。")
        for item in filters:
            if item.field == "seller_id":
                values = item.value if isinstance(item.value, list) else [item.value]
                entities.confirm_sellers(values)
        top = TOP.search(text)
        ranked = bool(top or RANK.search(text))
        dimensions = _groups(text, ranked, multiple_states)
        if (
            interactive
            and not dimensions
            and re.search(
                r"各(?:个)?(?:商品)?类目|类目销售额|类目.+(?:贡献|变化)|哪些类目", text
            )
            and not categories
        ):
            dimensions = ["product_category"]
        if TOTAL.search(text) and dimensions and "分别" not in text:
            raise ValueError("请确认要一个合计，还是按指定维度拆分。")
        if re.search(r"按(?:照)?分组|分别统计|分组查询", text) and not dimensions:
            raise ValueError("请明确分组维度，例如州、商品类目或卖家。")
        limit = (
            _number(top["n"])
            if top
            else 1
            if interactive and ranked and SINGLE.search(text)
            else None
        )
        if (
            interactive
            and RESTRICT.search(text)
            and not (filters or dimensions or top or FOLLOW.search(text))
        ):
            raise ValueError("请明确筛选的买家州、商品类目或卖家。")
    except ValueError as error:
        raise AgentIssue("semantic_ambiguity", str(error)) from error
    except RuntimeError as error:
        raise AgentIssue("configuration_error", str(error)) from error
    return filters, categories, dimensions, limit, ranked


def _merge_options(text, previous, filters, dimensions, limit, order):
    if previous is None:
        return filters, dimensions, limit, order
    overridden = {item.field for item in filters}
    retained = [
        item
        for item in previous.filters
        if item.field not in overridden
        and not CLEAR_FILTERS.search(text)
        and not (item.field == "customer_state" and CLEAR_STATE.search(text))
    ]
    if not dimensions and not TOTAL.search(text):
        dimensions = previous.dimensions
    if CLEAR_RANK.search(text):
        order = []
    elif not order:
        allowed = {previous.metric_id, *dimensions}
        order = [item for item in previous.order_by if item.field in allowed]
    if limit is None and dimensions and not CLEAR_RANK.search(text):
        limit = previous.limit
    return [*retained, *filters], dimensions, limit, order


def ground_short_query(
    intent: Intent,
    turn,
    tools,
    entities: EntityDictionary,
    *,
    period=None,
    analytical=False,
    interactive=False,
) -> ScopeEvidence:
    message = normalize(turn.message)
    pending = normalize(turn.pending_question or "")
    reply = period_reply(message) if interactive else None
    resumed = (
        pending_scope(pending, tools, None)
        if reply and pending and period is None and not analytical
        else None
    )
    resumed_plan = fill_period(resumed, reply) if resumed else None
    follow = intent.context_mode == "follow_up" and (
        FOLLOW.search(message)
        or YEAR_REPLY.fullmatch(message)
        or reply
        or interactive
        and any(me[0].upper() in STATES for me in STATE.finditer(message))
    )
    prior = turn.previous if follow else None
    inherited_date = turn.previous_provenance.get("time_range", {})
    if not (
        prior
        and prior.time_range
        and inherited_date.get("verified") is True
        and inherited_date.get("value") == prior.time_range.model_dump(mode="json")
        and inherited_date.get("source")
        in {"explicit_user", "deterministic_derived", "inherited_context"}
    ):
        prior, inherited_date = None, None
    if resumed_plan is not None:
        dates = resumed_plan.time_range
        date_evidence = _evidence(
            dates.model_dump(mode="json"),
            "deterministic_derived",
            message,
            turn.request_id,
            rule="explicit_period_for_pending_scope",
            pending_text_sha256=_reference(pending),
        )
    elif period is None:
        dates, date_evidence = _match_dates(
            message,
            pending,
            prior,
            inherited_date,
            turn.request_id,
            specific=interactive,
        )
    else:
        dates = period
        date_evidence = _evidence(
            dates.model_dump(mode="json"),
            "deterministic_derived",
            message,
            turn.request_id,
            rule="explicit_comparison_period",
        )
    text = pending if pending and date_evidence.get("pending_text_sha256") else message
    metrics = _metrics(text, tools.metrics)
    if len(metrics) > 1:
        raise AgentIssue("semantic_ambiguity", "请确认这次查询的一项业务指标。")
    if not follow and intent.context_mode == "follow_up":
        raise AgentIssue("semantic_ambiguity", "请明确要如何继承上一轮的查询条件。")
    if intent.context_mode == "follow_up" and (
        prior is None or not interactive and metrics and prior.metric_id not in metrics
    ):
        raise AgentIssue(
            "semantic_ambiguity", "切换或继承指标时，请明确重新指定查询范围。"
        )
    metric = next(iter(metrics), prior.metric_id if prior else None)
    if metric is None:
        raise UnresolvedQuerySemantics("请说明要查询的业务指标。")
    if intent.time_range is not None and intent.time_range != dates:
        raise AgentIssue(
            "semantic_ambiguity", "计划日期与可核验的用户日期不一致，请确认日期范围。"
        )
    if intent.metric_id is not None and intent.metric_id != metric:
        raise AgentIssue("semantic_ambiguity", "请确认要查询的业务指标。")
    verified = short_query_scope(
        Intent(task_type="simple_query", metric_id=metric, time_range=dates),
        None,
        tools.metrics,
    )
    new_filters, categories, groups, requested_limit, ranked = _options(
        text, entities, interactive=interactive
    )
    minimum = share = None
    if interactive and not analytical:
        try:
            shaped, shaped_limit, shaped_ranked, minimum, share = query_shape(
                text,
                metric,
                any(
                    f.field == "customer_state" and f.operator == "in"
                    for f in new_filters
                ),
            )
        except MissingQueryGrouping as error:
            raise UnresolvedQuerySemantics(str(error)) from error
        except ValueError as error:
            raise AgentIssue("semantic_ambiguity", str(error)) from error
        groups = shaped or groups
        requested_limit = shaped_limit
        ranked = shaped_ranked
    order = []
    if ranked and not analytical:
        order = [
            SortOrder(field=metric, direction="asc" if ASC.search(text) else "desc")
        ]
    filters, dimensions, limit, sort = _merge_options(
        text, prior, new_filters, groups, None if analytical else requested_limit, order
    )
    if interactive and prior and metric != prior.metric_id:
        allowed_dims = getattr(tools.metrics[metric][0], "allowed_dimensions", None)
        if allowed_dims is not None and any(
            dim not in allowed_dims for dim in dimensions
        ):
            raise AgentIssue(
                "semantic_ambiguity", "切换后的指标不支持当前分组维度，请重新指定维度。"
            )
        sort = [
            item.model_copy(update={"field": metric})
            if item.field == prior.metric_id
            else item
            for item in sort
        ]
    if (
        requested_limit is not None
        and not 1 <= requested_limit <= tools.limits.max_rows
    ) or (ranked and not dimensions):
        raise AgentIssue("semantic_ambiguity", "请确认有效的排名数量及分组维度。")
    plan = verified.model_copy(
        update={
            "filters": filters,
            "dimensions": dimensions,
            "limit": limit,
            "order_by": sort,
            "min_metric_exclusive": minimum,
            "share_top_n": share,
        }
    )
    registry, registry_path = tools.metrics[metric]
    aggregation = {
        "operator": registry.compiler_key,
        "distinct_field": "order_id"
        if registry.compiler_key == "item_sales_per_order"
        else COUNT_DISTINCT_FIELDS.get(registry.compiler_key),
    }
    records = {
        "time_range": date_evidence,
        "metric_id": _evidence(
            metric, "explicit_user", text, turn.request_id, rule=registry_path
        )
        if metrics
        else _inherited(metric, turn.previous_provenance["metric_id"]),
        "aggregation": _evidence(
            aggregation, "system_default", text, turn.request_id, rule=registry_path
        ),
        "default_filters": _evidence(
            registry.default_filters,
            "system_default",
            text,
            turn.request_id,
            rule=registry_path,
        ),
    }
    values = plan.model_dump(mode="json")
    for name, explicit in (
        ("dimensions", groups or TOTAL.search(text)),
        ("order_by", order),
        ("limit", requested_limit is not None),
    ):
        if not explicit and prior and values[name] and name in turn.previous_provenance:
            records[name] = _inherited(values[name], turn.previous_provenance[name])
        else:
            records[name] = _evidence(
                values[name],
                "deterministic_derived" if explicit else "system_default",
                text,
                turn.request_id,
                rule="explicit_query_shape"
                if explicit
                else "optional_query_plan_defaults",
            )
    for index, item in enumerate(filters):
        name = f"filter:{item.field}"
        value = values["filters"][index]
        if item in new_filters:
            detail = (
                {"mapping": categories, "rule": "ods.category_translation"}
                if item.field == "product_category"
                else {}
            )
            records[name] = _evidence(
                value, "deterministic_derived", text, turn.request_id, **detail
            )
        elif name in turn.previous_provenance:
            records[name] = _inherited(value, turn.previous_provenance[name])
    return ScopeEvidence(plan, records)


def _filter_signature(filters):
    return sorted(
        (
            item.field,
            item.operator,
            tuple(sorted(item.value))
            if isinstance(item.value, list)
            else (item.value,),
        )
        for item in filters
    )


def verify_semantic_draft(intent, turn, candidate, metrics, entities):
    """Check independently known slots before an inferred plan can be shown."""
    text = normalize(turn.message)
    dates, _ = _match_dates(text, "", None, None, turn.request_id, specific=True)
    recognized = _metrics(text, metrics)
    if (
        candidate.time_range != dates
        or intent.time_range is not None
        and intent.time_range != dates
        or intent.metric_id is not None
        and candidate.metric_id != intent.metric_id
        or recognized
        and recognized != {candidate.metric_id}
    ):
        raise AgentIssue(
            "semantic_ambiguity", "候选查询的指标或时间与可核验信息不一致。"
        )
    try:
        categories = entities.categories(text)
        filters, multiple_states = _filter_slots(text, resolved_categories=categories)
        for item in filters:
            if item.field == "seller_id":
                entities.confirm_sellers(
                    item.value if isinstance(item.value, list) else [item.value]
                )
        try:
            groups, _, _, _, _ = query_shape(text, candidate.metric_id, multiple_states)
        except MissingQueryGrouping:
            if not candidate.dimensions:
                raise ValueError("这条问题要求拆分，候选计划必须包含分组。") from None
            groups = []
    except ValueError as error:
        raise AgentIssue("semantic_ambiguity", str(error)) from error
    except RuntimeError as error:
        raise AgentIssue("configuration_error", "业务实体字典当前不可用。") from error
    if _filter_signature(filters) != _filter_signature(candidate.filters):
        raise AgentIssue("semantic_ambiguity", "候选查询包含无法核验或遗漏的筛选条件。")
    if (
        groups or NO_GROUP.search(text) or TOTAL.search(text)
    ) and groups != candidate.dimensions:
        raise AgentIssue("semantic_ambiguity", "候选查询更改了明确的汇总或分组要求。")


def verify_query_semantics(
    expected: QueryPlan, actual: QueryPlan, *, allow_total=False
):
    if (expected.metric_id, expected.time_range) != (
        actual.metric_id,
        actual.time_range,
    ):
        raise AgentIssue("invalid_plan", "查询计划的指标或日期与已核验范围不一致。")
    if _filter_signature(expected.filters) != _filter_signature(actual.filters):
        raise AgentIssue("semantic_filter", "查询计划的筛选与用户明确的范围不一致。")
    if expected.dimensions != actual.dimensions and not (
        allow_total and not actual.dimensions
    ):
        raise AgentIssue("semantic_grain", "查询计划的合计或分组与用户要求不一致。")
    if expected.limit != actual.limit:
        raise AgentIssue("semantic_order", "查询计划的排序或数量与用户要求不一致。")
    if expected.order_by != actual.order_by:
        default_desc = (
            expected.order_by == []
            and bool(expected.dimensions)
            and expected.limit is None
            and actual.limit is None
            and actual.order_by
            == [SortOrder(field=expected.metric_id, direction="desc")]
        )
        if not default_desc:
            raise AgentIssue("semantic_order", "查询计划的排序或数量与用户要求不一致。")
    if (expected.min_metric_exclusive, expected.share_top_n) != (
        actual.min_metric_exclusive,
        actual.share_top_n,
    ):
        raise AgentIssue("semantic_filter", "聚合阈值或占比范围与用户要求不一致。")


def ground_comparison_dates(message):
    try:
        return comparison_periods(normalize(message))
    except (ValueError, OverflowError) as error:
        raise AgentIssue(
            "semantic_ambiguity", "请明确提供用于比较的两个期间和年份。"
        ) from error


def optional_analysis_limit(text):
    if top := TOP.search(normalize(text)):
        try:
            return _number(top["n"])
        except ValueError as error:
            raise AgentIssue("semantic_ambiguity", "请确认有效的排名数量。") from error
    return None
