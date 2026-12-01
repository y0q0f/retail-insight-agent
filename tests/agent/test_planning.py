import pytest

from retail_insight_agent.agent.models import AgentIssue, Intent, TaskPlan
from retail_insight_agent.agent.planning import merge_query, require_supported_plan
from retail_insight_agent.query import QueryPlan

PREVIOUS = QueryPlan(
    metric_id="item_sales_amount",
    time_range={"start": "2018-07-01", "end": "2018-08-01"},
    filters=[
        {"field": "customer_state", "operator": "eq", "value": "RJ"},
        {"field": "seller_id", "operator": "eq", "value": "s1"},
    ],
    dimensions=["seller_id"],
)
FOLLOW_UP = Intent(task_type="simple_query", context_mode="follow_up")


def test_followup_replaces_same_filter_and_adds_dimension():
    patch = QueryPlan(
        filters=[{"field": "customer_state", "operator": "eq", "value": "SP"}],
        dimensions=["product_category"],
    )
    result = merge_query(PREVIOUS, patch, FOLLOW_UP)
    assert result.metric_id == PREVIOUS.metric_id
    assert result.time_range == PREVIOUS.time_range
    assert {item.field: item.value for item in result.filters} == {
        "customer_state": "SP",
        "seller_id": "s1",
    }
    assert result.dimensions == ["seller_id", "product_category"]


def test_followup_replaces_date_and_can_clear_filters():
    patch = QueryPlan(
        time_range={"start": "2018-08-01", "end": "2018-09-01"},
        filters=[],
        dimensions=[],
    )
    result = merge_query(PREVIOUS, patch, FOLLOW_UP)
    assert result.time_range == patch.time_range
    assert result.filters == result.dimensions == []


def test_changed_metric_requires_confirmation_for_inherited_conditions():
    with pytest.raises(AgentIssue) as caught:
        merge_query(PREVIOUS, QueryPlan(metric_id="item_sales_aov"), FOLLOW_UP)
    assert caught.value.category == "semantic_ambiguity"


def test_new_query_does_not_reuse_previous_conditions():
    patch = QueryPlan(dimensions=["product_category"])
    assert merge_query(PREVIOUS, patch, Intent(task_type="simple_query")) == patch


@pytest.mark.parametrize("dependency", [["second"], ["missing"], ["first", "first"]])
def test_dependencies_must_be_unique_and_earlier(dependency):
    plan = TaskPlan(
        task_type="comparison",
        goal="compare",
        expected_output="tables",
        steps=[
            {
                "step_id": "first",
                "tool_name": "query_data",
                "arguments": {},
                "purpose": "first",
            },
            {
                "step_id": "second",
                "tool_name": "query_data",
                "arguments": {},
                "purpose": "second",
                "depends_on": dependency,
            },
        ],
    )
    with pytest.raises(AgentIssue, match="依赖"):
        require_supported_plan(plan, Intent(task_type="comparison"), 6)


def test_explicit_scope_for_new_metric_does_not_inherit_old_grouping_or_filters():
    patch = QueryPlan(
        metric_id="item_sales_aov",
        time_range=PREVIOUS.time_range,
        dimensions=["product_category"],
        filters=[{"field": "customer_state", "operator": "eq", "value": "SP"}],
    )
    assert merge_query(PREVIOUS, patch, FOLLOW_UP) == patch


def test_removing_an_inherited_sort_dimension_requires_clarification():
    prior = QueryPlan.model_validate(
        PREVIOUS.model_dump()
        | {
            "order_by": [{"field": "seller_id", "direction": "asc"}],
        }
    )
    with pytest.raises(AgentIssue) as caught:
        merge_query(prior, QueryPlan(dimensions=[]), FOLLOW_UP)
    assert caught.value.category == "semantic_ambiguity"
