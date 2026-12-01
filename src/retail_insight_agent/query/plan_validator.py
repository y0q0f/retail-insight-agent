from collections.abc import Mapping

from pydantic import ValidationError

from ..semantic.registry import INPUTS, Metric
from .compiler import CALENDAR_FIELDS, MONTH_FIELD
from .models import ErrorCategory, QueryIssue, QueryLimits, QueryPlan
from .views import SOURCE, VIEW_COLUMNS

FILTER_OPERATORS = frozenset({"eq", "ne", "in"})
PlanInput = QueryPlan | Mapping[str, object] | str


def parse_plan(raw: PlanInput) -> QueryPlan:
    try:
        if isinstance(raw, str):
            if len(raw) > 24_000:
                raise QueryIssue(
                    ErrorCategory.RESOURCE_LIMIT, "Query plan is too large."
                )
            return QueryPlan.model_validate_json(raw)
        if isinstance(raw, QueryPlan):
            raw = raw.model_dump()
        return QueryPlan.model_validate(raw)
    except ValidationError as error:
        code = ErrorCategory.PLAN_PARSE_FAILED
        for item in error.errors(include_input=False):
            if item["loc"] and item["loc"][0] == "filters":
                code = ErrorCategory.INVALID_FILTER
                break
            if item["type"] == "missing" and item["loc"][:1] == ("time_range",):
                code = ErrorCategory.SEMANTIC_AMBIGUITY
        message = (
            "请提供完整的开始与结束日期。"
            if code == ErrorCategory.SEMANTIC_AMBIGUITY
            else "Invalid query plan fields."
        )
        raise QueryIssue(code, message) from error


def validate_plan(
    plan: QueryPlan, metrics: Mapping[str, tuple[Metric, str]], limits: QueryLimits
) -> Metric:
    if plan.clarification_question:
        raise QueryIssue(ErrorCategory.SEMANTIC_AMBIGUITY, plan.clarification_question)
    if plan.metric_id is None or plan.time_range is None:
        raise QueryIssue(
            ErrorCategory.SEMANTIC_AMBIGUITY, "请提供要查询的指标以及开始与结束日期。"
        )
    if plan.time_range.start >= plan.time_range.end:
        raise QueryIssue(
            ErrorCategory.PLAN_PARSE_FAILED,
            "The start date must precede the exclusive end date.",
        )
    if plan.metric_id not in metrics:
        raise QueryIssue(ErrorCategory.UNKNOWN_METRIC, "Unknown metric ID.")
    metric, _ = metrics[plan.metric_id]
    required = {
        metric.time_column,
        *metric.default_filters,
        *metric.allowed_dimensions,
        *INPUTS[metric.compiler_key],
    }
    if metric.source_model != SOURCE or not required <= VIEW_COLUMNS.keys():
        raise QueryIssue(
            ErrorCategory.CONFIGURATION_ERROR,
            "Metric cannot use the approved query view.",
        )
    dimensions = set(plan.dimensions)
    allowed = set(metric.allowed_dimensions)
    if not dimensions <= allowed | CALENDAR_FIELDS.keys() or len(dimensions) != len(
        plan.dimensions
    ):
        raise QueryIssue(
            ErrorCategory.UNKNOWN_DIMENSION, "Unsupported or duplicate dimensions."
        )
    if MONTH_FIELD in dimensions and (
        dimensions != {MONTH_FIELD}
        or (plan.time_range.end - plan.time_range.start).days > 732
    ):
        raise QueryIssue(
            ErrorCategory.RESOURCE_LIMIT, "月度序列最多两年，按月份单独分组。"
        )
    if plan.min_metric_exclusive is not None and not dimensions:
        raise QueryIssue(ErrorCategory.INVALID_FILTER, "指标阈值需要明确的分组维度。")
    if plan.share_top_n is not None and (
        metric.compiler_key != "sum_item_price"
        or len(dimensions) != 1
        or MONTH_FIELD in dimensions
        or plan.limit is not None
        or plan.min_metric_exclusive is not None
        or [(item.field, item.direction) for item in plan.order_by]
        != [(metric.metric_id, "desc")]
    ):
        raise QueryIssue(
            ErrorCategory.INVALID_FILTER, "占比需要完整、按销售额降序排列的分组结果。"
        )
    for item in plan.filters:
        if (
            item.field not in allowed
            or VIEW_COLUMNS[item.field] != "VARCHAR"
            or item.operator not in FILTER_OPERATORS
        ):
            raise QueryIssue(
                ErrorCategory.INVALID_FILTER, "Unsupported filter field or operator."
            )
        if (item.operator == "in") != isinstance(item.value, list):
            raise QueryIssue(
                ErrorCategory.INVALID_FILTER,
                "Use a list for in and a string for eq or ne.",
            )
    sortable = dimensions | {metric.metric_id}
    sort_fields = [item.field for item in plan.order_by]
    if not set(sort_fields) <= sortable or len(sort_fields) != len(set(sort_fields)):
        raise QueryIssue(
            ErrorCategory.UNKNOWN_DIMENSION,
            "Sort fields must be unique projected columns.",
        )
    if plan.limit is not None and not 1 <= plan.limit <= limits.max_rows:
        raise QueryIssue(
            ErrorCategory.RESOURCE_LIMIT,
            "Requested row limit is outside the allowed range.",
        )
    return metric
