from pathlib import Path

import pytest

from retail_insight_agent.query.compiler import MONTH_EXPRESSION, compile_query
from retail_insight_agent.query.models import ErrorCategory, QueryIssue, QueryLimits
from retail_insight_agent.query.plan_validator import parse_plan, validate_plan
from retail_insight_agent.query.sql_validator import validate_sql
from retail_insight_agent.semantic.registry import Metric, read_yaml

ROOT = Path(__file__).resolve().parents[2]


def test_customer_identity_is_aggregate_only():
    with pytest.raises(QueryIssue, match="only available for the approved count"):
        validate_sql(
            "SELECT customer_unique_id FROM ads.ads_query_order_items LIMIT 2",
            ("customer_unique_id",),
            0,
            501,
        )


@pytest.mark.parametrize(
    "metric_id", ["item_sales_amount", "completed_order_count", "item_sales_aov"]
)
def test_compiler_uses_positional_parameters(metric_id):
    path = ROOT / f"config/metrics/{metric_id}.yaml"
    registry = {metric_id: (Metric.model_validate(read_yaml(path)), str(path))}
    value = "O'Reilly; reserved punctuation"
    plan = parse_plan(
        {
            "metric_id": metric_id,
            "time_range": {"start": "2018-07-01", "end": "2018-08-01"},
            "dimensions": ["customer_state", "seller_id"],
            "filters": [
                {"field": "seller_id", "operator": "ne", "value": value},
                {"field": "customer_state", "operator": "in", "value": ["SP", "RJ"]},
            ],
            "order_by": [{"field": metric_id, "direction": "desc"}],
        }
    )
    limits = QueryLimits()
    query = compile_query(plan, validate_plan(plan, registry, limits), limits)
    sql = validate_sql(query.sql, query.columns, len(query.values), limits.max_rows + 1)
    assert value not in sql
    assert query.values[2:] == ("delivered", value, "SP", "RJ")
    assert sql.count("?") == 6
    assert "LIMIT 501" in sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT price FROM ods.order_items LIMIT 1",
        "SELECT missing FROM ads.ads_query_order_items LIMIT 1",
        "SELECT * FROM ads.ads_query_order_items LIMIT 1",
        "SELECT price FROM ads.ads_query_order_items",
        "SELECT price FROM ads.ads_query_order_items LIMIT 10000",
        "SELECT price FROM ads.ads_query_order_items LIMIT 1; SELECT 1",
        "SELECT read_csv_auto(?) AS price LIMIT 1",
        "SELECT price FROM range(1) LIMIT 1",
        "SELECT price FROM ads.ads_query_order_items WHERE seller_id = 'literal' LIMIT 1",
        "DROP TABLE example",
        "COPY example",
        "ATTACH ?",
        "INSTALL placeholder",
        "LOAD placeholder",
        "DETACH placeholder",
        "PRAGMA placeholder",
        "SET threads = 1",
    ],
)
def test_non_compiler_sql_is_rejected_before_execution(sql):
    with pytest.raises(QueryIssue) as caught:
        validate_sql(sql, ("price",), 0, 501)
    assert caught.value.category == ErrorCategory.SQL_VALIDATION_FAILED


def test_grouped_threshold_on_calendar_month_is_parameterized(query_tools):
    plan = {
        "metric_id": "item_sales_amount",
        "time_range": {"start": "2018-07-01", "end": "2018-09-01"},
        "dimensions": ["order_month"],
        "min_metric_exclusive": 90.9,
    }
    result = query_tools.query_data(plan)
    assert result.rows == [["2018-08-01", 100]]
    assert "HAVING SUM" in result.executed_sql and "90.9" not in result.executed_sql
    assert result.parameters[-1].value_type == "number"


@pytest.mark.parametrize(
    ("expression", "condition"),
    [
        (MONTH_EXPRESSION.replace("'MONTH'", "'DAY'"), 'SUM("price") > ?'),
        (MONTH_EXPRESSION, 'COUNT("price") > ?'),
    ],
)
def test_validator_rejects_unapproved_time_group_or_threshold(expression, condition):
    sql = (
        f'SELECT {expression} AS order_month, SUM("price") AS sales '
        f"FROM ads.ads_query_order_items GROUP BY {expression} HAVING {condition} LIMIT 501"
    )
    with pytest.raises(QueryIssue, match="Unexpected"):
        validate_sql(sql, ("order_month", "sales"), 1, 501)
