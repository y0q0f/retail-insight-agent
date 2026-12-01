from dataclasses import dataclass
from datetime import date

from ..semantic.registry import COUNT_DISTINCT_FIELDS, Metric
from .models import ParameterSummary, QueryLimits, QueryPlan
from .views import VIEW

AGGREGATES = {
    "sum_item_price": 'SUM("price")',
    "item_sales_per_order": 'SUM("price") / NULLIF(COUNT(DISTINCT "order_id"), 0)',
    "sum_freight_value": 'SUM("freight_value")',
    "sum_gross_gmv": 'SUM("price" + "freight_value")',
    "freight_share_of_gmv": 'SUM("freight_value") / NULLIF(SUM("price" + "freight_value"), 0)',
    "freight_per_order": 'SUM("freight_value") / NULLIF(COUNT(DISTINCT "order_id"), 0)',
    "count_order_items": 'COUNT("order_id")',
    **{
        operation: f'COUNT(DISTINCT "{field}")'
        for operation, field in COUNT_DISTINCT_FIELDS.items()
    },
}
MONTH_FIELD = "order_month"
MONTH_EXPRESSION = (
    """STRFTIME(DATE_TRUNC('MONTH', "order_purchase_timestamp"), '%Y-%m-%d')"""
)
YEAR_FIELD = "order_year"
CALENDAR_FIELDS = {
    MONTH_FIELD: MONTH_EXPRESSION,
    YEAR_FIELD: """STRFTIME("order_purchase_timestamp", '%Y')""",
}


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    values: tuple[str | date | float, ...]
    parameters: tuple[ParameterSummary, ...]
    columns: tuple[str, ...]


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def compile_query(
    plan: QueryPlan, metric: Metric, limits: QueryLimits
) -> CompiledQuery:
    """Compile a previously validated plan using the projected item-grain ADS view."""
    assert plan.time_range is not None
    values: list[str | date | float] = [plan.time_range.start, plan.time_range.end]
    parameters = [
        ParameterSummary(field="start", value_type="date"),
        ParameterSummary(field="end", value_type="date"),
    ]
    time_column = _quote(metric.time_column)
    conditions = [f"{time_column} >= ?", f"{time_column} < ?"]

    for field, value in sorted(metric.default_filters.items()):
        conditions.append(f"{_quote(field)} = ?")
        values.append(value)
        parameters.append(ParameterSummary(field=field, value_type="text"))
    for item in plan.filters:
        field = _quote(item.field)
        if isinstance(item.value, list):
            placeholders = ", ".join("?" for _ in item.value)
            conditions.append(f"{field} IN ({placeholders})")
            terms = item.value
        else:
            operation = "=" if item.operator == "eq" else "<>"
            conditions.append(f"{field} {operation} ?")
            terms = [item.value]
        values.extend(terms)
        parameters.extend(
            ParameterSummary(field=item.field, value_type="text") for _ in terms
        )

    dimensions = [
        CALENDAR_FIELDS.get(field, _quote(field)) for field in plan.dimensions
    ]
    projections = [
        f'{expression} AS "{field}"' if field in CALENDAR_FIELDS else expression
        for field, expression in zip(plan.dimensions, dimensions, strict=True)
    ]
    aggregate = f"{AGGREGATES[metric.compiler_key]} AS {_quote(metric.metric_id)}"
    query = [
        f"SELECT {', '.join([*projections, aggregate])}",
        f"FROM {VIEW}",
        f"WHERE {' AND '.join(conditions)}",
    ]
    if dimensions:
        query.append(f"GROUP BY {', '.join(dimensions)}")
    if plan.min_metric_exclusive is not None:
        query.append(f"HAVING {AGGREGATES[metric.compiler_key]} > ?")
        values.append(plan.min_metric_exclusive)
        parameters.append(
            ParameterSummary(field="min_metric_exclusive", value_type="number")
        )
    sort = [
        f"{_quote(item.field)} {item.direction.upper()} NULLS LAST"
        for item in plan.order_by
    ]
    ordered_fields = {item.field for item in plan.order_by}
    sort.extend(
        f"{_quote(field)} ASC NULLS LAST"
        for field in plan.dimensions
        if field not in ordered_fields
    )
    if sort:
        query.append(f"ORDER BY {', '.join(sort)}")
    # One sentinel row detects an unbounded report that exceeded the service cap.
    sql_limit = plan.limit if plan.limit is not None else limits.max_rows + 1
    query.append(f"LIMIT {sql_limit}")
    return CompiledQuery(
        "\n".join(query),
        tuple(values),
        tuple(parameters),
        (*plan.dimensions, metric.metric_id),
    )
