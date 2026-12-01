from pathlib import Path

import pytest

from retail_insight_agent.query.models import ErrorCategory, QueryIssue, QueryLimits
from retail_insight_agent.query.plan_validator import parse_plan, validate_plan
from retail_insight_agent.semantic.registry import Metric, read_yaml

ROOT = Path(__file__).resolve().parents[2]
BASE = {
    "metric_id": "item_sales_amount",
    "time_range": {"start": "2018-07-01", "end": "2018-08-01"},
}


@pytest.fixture
def registry():
    path = ROOT / "config/metrics/item_sales_amount.yaml"
    return {"item_sales_amount": (Metric.model_validate(read_yaml(path)), str(path))}


@pytest.mark.parametrize(
    ("changes", "category"),
    [
        ({"metric_id": "missing"}, ErrorCategory.UNKNOWN_METRIC),
        ({"dimensions": ["order_id"]}, ErrorCategory.UNKNOWN_DIMENSION),
        ({"dimensions": ["seller_id", "seller_id"]}, ErrorCategory.UNKNOWN_DIMENSION),
        (
            {"order_by": [{"field": "seller_id", "direction": "asc"}]},
            ErrorCategory.UNKNOWN_DIMENSION,
        ),
        (
            {
                "filters": [
                    {"field": "order_status", "operator": "eq", "value": "canceled"}
                ]
            },
            ErrorCategory.INVALID_FILTER,
        ),
        (
            {"filters": [{"field": "seller_id", "operator": "in", "value": "s1"}]},
            ErrorCategory.INVALID_FILTER,
        ),
        (
            {"filters": [{"field": "seller_id", "operator": "eq", "value": 1}]},
            ErrorCategory.INVALID_FILTER,
        ),
        (
            {
                "filters": [
                    {"field": "seller_id", "operator": "contains", "value": "s1"}
                ]
            },
            ErrorCategory.INVALID_FILTER,
        ),
        ({"limit": 0}, ErrorCategory.RESOURCE_LIMIT),
        ({"limit": 501}, ErrorCategory.RESOURCE_LIMIT),
        ({"limit": True}, ErrorCategory.PLAN_PARSE_FAILED),
        ({"time_range": {"start": "2018-07-01"}}, ErrorCategory.SEMANTIC_AMBIGUITY),
        ({"time_range": None}, ErrorCategory.SEMANTIC_AMBIGUITY),
        ({"metric_id": None}, ErrorCategory.SEMANTIC_AMBIGUITY),
        (
            {"clarification_question": "要查询哪个州？"},
            ErrorCategory.SEMANTIC_AMBIGUITY,
        ),
        (
            {"time_range": {"start": "2018-02-30", "end": "2018-08-01"}},
            ErrorCategory.PLAN_PARSE_FAILED,
        ),
        (
            {"time_range": {"start": "2018-07-01", "end": "2018-07-01"}},
            ErrorCategory.PLAN_PARSE_FAILED,
        ),
        (
            {"time_range": {"start": "2018-08-01", "end": "2018-07-01"}},
            ErrorCategory.PLAN_PARSE_FAILED,
        ),
        ({"sql": "SELECT 1"}, ErrorCategory.PLAN_PARSE_FAILED),
    ],
)
def test_plan_failures(registry, changes, category):
    with pytest.raises(QueryIssue) as caught:
        validate_plan(parse_plan(BASE | changes), registry, QueryLimits())
    assert caught.value.category == category


def test_plan_accepts_multidimension_and_rejects_malformed_json(registry):
    plan = parse_plan(
        BASE | {"dimensions": ["customer_state", "product_category"], "limit": 500}
    )
    assert validate_plan(plan, registry, QueryLimits()).metric_id == "item_sales_amount"
    with pytest.raises(QueryIssue) as caught:
        parse_plan("{")
    assert caught.value.category == ErrorCategory.PLAN_PARSE_FAILED
