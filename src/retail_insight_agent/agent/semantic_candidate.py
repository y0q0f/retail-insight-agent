"""Present a validated query scope for explicit, same-session confirmation."""

from ..query.models import QueryPlan
from .provenance import _evidence

DIMENSION_LABELS = {
    "customer_state": "买家州",
    "product_category": "商品类目",
    "seller_id": "卖家",
    "order_year": "年份",
    "order_month": "月份",
}
CONFIRM = "确认执行"


def describe_candidate(plan: QueryPlan, metrics) -> str:
    metric, _ = metrics[plan.metric_id]
    labels = DIMENSION_LABELS | {plan.metric_id: metric.display_name}
    dimensions = "、".join(labels.get(field, field) for field in plan.dimensions)
    restrictions = "；".join(
        f"{labels.get(item.field, item.field)}"
        f"{ {'eq': '等于', 'ne': '排除', 'in': '包含'}[item.operator] }"
        + ("、".join(item.value) if isinstance(item.value, list) else item.value)
        for item in plan.filters
    )
    order = "、".join(
        f"{labels.get(item.field, item.field)}{'升序' if item.direction == 'asc' else '降序'}"
        for item in plan.order_by
    )
    conditions = [
        f"指标：{metric.display_name}。{metric.description}",
        f"日期：[{plan.time_range.start}, {plan.time_range.end})",
        f"分组：{dimensions or '合计'}",
        f"筛选：{restrictions or '无附加筛选'}",
    ]
    if order:
        conditions.append(f"排序：{order}")
    if plan.limit is not None:
        conditions.append(f"最多 {plan.limit} 行")
    if plan.min_metric_exclusive is not None:
        conditions.append(f"仅保留指标值大于 {plan.min_metric_exclusive:g} 的分组")
    if plan.share_top_n is not None:
        conditions.append(f"计算前 {plan.share_top_n} 个分组的占比")
    return (
        "请核对我理解的查询范围。\n"
        + "\n".join(conditions)
        + f"\n如与需求一致，请回复「{CONFIRM}」。"
    )


def confirmed_provenance(plan: QueryPlan, turn) -> dict:
    values = plan.model_dump(mode="json")
    return {
        slot: _evidence(
            value,
            "explicit_user",
            turn.message,
            turn.request_id,
            rule="confirmed_semantic_candidate",
        )
        for slot, value in values.items()
        if slot != "clarification_question"
    }
