"""Translate explicit follow-up changes against the last validated query."""

import re
from dataclasses import dataclass

from ..query.language import (
    ASC,
    DATE,
    DIMENSION_TERM,
    DIMENSIONS,
    ISO_DATE,
    MULTI,
    RANK,
    SINGLE,
    TOP,
    _filter_slots,
    _groups,
    _metric_matches,
    _number,
    named_periods,
    normalize,
    period_override,
    unsupported_hint,
)
from ..query.models import DimensionFilter, QueryPlan, SortOrder

CHANGE = re.compile(
    r"^(?:刚才|上次|换成|改成|改为|改查|取消|去掉|移除|重新查|再看|再按|只看|仅看|只要)"
)
REPLACE_PATCH = re.compile(r"(?:把|将|从).{1,20}(?:换成|改成|改为|替换为|变成)")
DRILL_DOWN = re.compile(r"^(?:其中|里面|在这(?:里|其中))")
SORT_ONLY = re.compile(
    r"^(?:按|改成|改为|换成)?(?:升序|降序|从低到高|从高到低)(?:排列|排序)?[？?。！!]*$"
)
ORDINAL_REF = re.compile(
    r"第(?P<rank>[一二三四五1-5])(?:名|位|个)?(?:那个|那家|的)?(?P<dim>买家州|客户州|州|商品类目|商品类别|类目|类别|品类|卖家)"
)
METRIC_REPLY_TAIL = re.compile(r"(?:呢|怎么样|看看)[？?。！!]*$")
REGION_REPLY = re.compile(r"^(?:那)?[a-z]{2}州(?:呢|怎么样)?[？?。！!]*$")
RECENT_PAIR = re.compile(r"(?:这|刚才(?:的)?)(?:两|2|二)个州.{0,8}(?:对比|比较)")
FILTER_CLEAR = re.compile(
    r"(?:取消|去掉|移除)(?:掉)?(?:地区|区域|州|买家州)(?:的)?(?:限制|筛选|条件)"
)
ALL = re.compile(r"重新查全部|取消所有筛选|取消全部筛选")
RANK_CLEAR = re.compile(
    r"(?:取消|去掉)(?:排名|前[一二三四五六七八九十百0-9]+名|top[0-9]+)"
)
NEW_SCOPE = re.compile(r"换成|改成|改为|改查|再看|其他条件")
SEPARATE_STATES = re.compile(
    r"(?:分别|各自)(?:查|看|比较|对比|给|报|列|算)|按(?:买家)?州分开"
)


@dataclass(frozen=True)
class ContextPatch:
    plan: QueryPlan
    replace_dimensions: bool = False
    replace_filters: bool = False


def context_patch(
    text,
    previous: QueryPlan | None,
    metrics,
    max_rows: int,
    *,
    allow_unchanged=False,
    recent_states=(),
    entities=None,
    last_entities=(),
) -> ContextPatch | None:
    message = normalize(text)
    if RECENT_PAIR.search(message):
        if previous is None or len(recent_states) != 2:
            raise ValueError("请指出要比较的两个买家州。")
        return ContextPatch(
            QueryPlan(
                dimensions=["customer_state"],
                limit=None,
                filters=[
                    DimensionFilter(
                        field="customer_state", operator="in", value=list(recent_states)
                    )
                ],
                order_by=[SortOrder(field=previous.metric_id, direction="desc")],
            ),
            replace_dimensions=True,
        )
    named = named_periods(message)
    dated = bool(named or DATE.search(message) or ISO_DATE.search(message))
    time_reply = (
        dated
        and message.startswith(("那", "那么"))
        and bool(re.search(r"呢[？?。]*$", message))
    )
    requested_metrics = _metric_matches(message, metrics)
    switch = requested_metrics - {previous.metric_id} if previous else set()
    metric_follow = bool(
        previous is not None
        and len(requested_metrics) == 1
        and switch
        and not dated
        and not MULTI.search(message)
        and (
            NEW_SCOPE.search(message)
            or time_reply
            or METRIC_REPLY_TAIL.search(message)
            or message.startswith(("那", "那么", "再", "换", "改"))
            or len(message) <= 14
        )
    )
    ordinal_match = ORDINAL_REF.search(message)
    sort_only = bool(SORT_ONLY.fullmatch(message))
    if not (
        CHANGE.search(message)
        or REPLACE_PATCH.search(message)
        or DRILL_DOWN.search(message)
        or REGION_REPLY.fullmatch(message)
        or time_reply
        or sort_only
        or metric_follow
        or ordinal_match
    ) or unsupported_hint(message):
        return None
    if dated and not (
        NEW_SCOPE.search(message)
        or time_reply
        or REPLACE_PATCH.search(message)
        or ordinal_match
        or message.startswith(("刚才", "上次"))
    ):
        return None
    if previous is None:
        if message.startswith(
            ("刚才", "上次", "换成", "改成", "改为", "取消", "去掉", "移除", "重新查")
        ) or REPLACE_PATCH.search(message):
            raise ValueError("当前没有可继承的查询范围，请补充指标和日期。")
        return None

    if switch and (len(requested_metrics) != 1 or not metric_follow):
        raise ValueError("请确认切换指标后要使用的日期、筛选和分组。")
    if re.search(r"所有订单|全部订单|未送达|取消订单|跨会话|其他会话", message):
        return None
    changes = {}
    replace_filters = replace_dimensions = False
    if ALL.search(message):
        changes.update(filters=[], limit=None)
        replace_filters = True
    elif FILTER_CLEAR.search(message):
        changes["filters"] = [
            item for item in previous.filters if item.field != "customer_state"
        ]
        replace_filters = True
    elif RANK_CLEAR.search(message):
        changes["limit"] = None
    elif sort_only:
        if not previous.dimensions:
            raise ValueError("当前查询未分组，请先指定要排名的维度。")
        changes["order_by"] = [
            SortOrder(
                field=previous.metric_id,
                direction="asc" if ASC.search(message) else "desc",
            )
        ]
    else:
        categories = entities.categories(message) if entities is not None else None
        slots, multi_state = _filter_slots(message, resolved_categories=categories)
        if ordinal_match:
            target_dim = DIMENSIONS[ordinal_match["dim"]]
            rank = _number(ordinal_match["rank"])
            matched_entry = next(
                (
                    entry
                    for entry in last_entities
                    if entry.get("dimension") == target_dim
                ),
                None,
            )
            if not matched_entry or not 1 <= rank <= len(
                matched_entry.get("values", [])
            ):
                raise ValueError("当前没有可引用的上一轮排名结果，请直接指定名称或代码。")
            ordinal_filter = DimensionFilter(
                field=target_dim,
                operator="eq",
                value=matched_entry["values"][rank - 1],
            )
            slots = [item for item in slots if item.field != target_dim] + [
                ordinal_filter
            ]
        separate_states = bool(SEPARATE_STATES.search(message) and multi_state)
        repeat = bool(re.search(r"再(?:对比|比较)|(?:对比|比较)一次", message))
        if (
            MULTI.search(message)
            and not separate_states
            and not allow_unchanged
            and not repeat
        ):
            return None
        if slots:
            changes["filters"] = slots
        grouping = re.search(
            r"(?:再?按|换成|改成|改为)(?:按)?(.+?)(?:拆分|分组|$)", message
        )
        if grouping:
            matched = DIMENSION_TERM.match(grouping[1])
            if matched and slots and multi_state and SEPARATE_STATES.search(message):
                raise ValueError("请确认分别按州出总量，还是按州和其他维度拆分。")
            if matched and (matched[0] != "州" or not slots):
                dimension = DIMENSIONS[matched[0]]
                changes["dimensions"] = [dimension]
                changes["order_by"] = [
                    item
                    for item in previous.order_by
                    if item.field in {previous.metric_id, dimension}
                ]
                replace_dimensions = True
        if not replace_dimensions and (
            DRILL_DOWN.search(message) or ordinal_match or RANK.search(message)
        ):
            ranked_groups = _groups(
                message, bool(TOP.search(message) or RANK.search(message)), multi_state
            )
            if len(ranked_groups) == 1 and ranked_groups != previous.dimensions:
                dimension = ranked_groups[0]
                changes["dimensions"] = [dimension]
                replace_dimensions = True
                if RANK.search(message) or TOP.search(message):
                    changes["order_by"] = [
                        SortOrder(
                            field=previous.metric_id,
                            direction="asc" if ASC.search(message) else "desc",
                        )
                    ]
                    if SINGLE.search(message) and not TOP.search(message):
                        changes["limit"] = 1
        if separate_states and not replace_dimensions:
            changes.update(dimensions=["customer_state"], limit=None)
            changes["order_by"] = [
                item
                for item in previous.order_by
                if item.field in {previous.metric_id, "customer_state"}
            ]
            replace_dimensions = True
        if dated:
            if not previous.time_range:
                raise ValueError("请先提供原查询的时间范围。")
            changes["time_range"] = period_override(message, previous.time_range)
        if top := TOP.search(message):
            limit = _number(top["n"])
            if not changes.get("dimensions", previous.dimensions):
                raise ValueError("请确认按州、商品类目还是卖家排名。")
            if not 1 <= limit <= max_rows:
                raise ValueError(f"排名数量须在 1 到 {max_rows} 的查询上限内。")
            changes["limit"] = limit
            if not changes.get("order_by", previous.order_by) or ASC.search(message):
                changes["order_by"] = [
                    SortOrder(
                        field=previous.metric_id,
                        direction="asc" if ASC.search(message) else "desc",
                    )
                ]
    if switch:
        metric = next(iter(switch))
        target_dims = changes.get("dimensions", previous.dimensions)
        allowed_dims = getattr(metrics[metric][0], "allowed_dimensions", None)
        if allowed_dims is not None and any(
            dim not in allowed_dims for dim in target_dims
        ):
            raise ValueError("切换后的指标不支持当前分组维度，请重新指定维度。")
        changes["metric_id"] = metric
        changes.setdefault("time_range", previous.time_range)
        combined = {item.field: item for item in previous.filters}
        combined.update({item.field: item for item in changes.get("filters", [])})
        changes["filters"] = (
            changes["filters"] if replace_filters else list(combined.values())
        )
        changes.setdefault("dimensions", previous.dimensions)
        changes["order_by"] = [
            item.model_copy(update={"field": metric})
            if item.field == previous.metric_id
            else item
            for item in changes.get("order_by", previous.order_by)
        ]
        changes.setdefault("limit", previous.limit)
    if not changes:
        if allow_unchanged or message.startswith(("只看", "仅看", "只要")):
            return None
        raise ValueError("请说明要修改的时间、筛选、分组或排名数量。")
    return ContextPatch(QueryPlan(**changes), replace_dimensions, replace_filters)
