import json
from unittest.mock import Mock

import pytest

from retail_insight_agent.agent import AgentLimits, open_agent

JUNE = {"start": "2018-06-01", "end": "2018-07-01"}
JULY = {"start": "2018-07-01", "end": "2018-08-01"}
FILTERS = [{"field": "customer_state", "operator": "eq", "value": "SP"}]
SALES = "item_sales_amount"


def planner_for(steps, task_type="attribution"):
    planner = Mock()
    planner.classify.return_value = json.dumps({"task_type": task_type})
    planner.build_task_plan.return_value = json.dumps(
        {
            "task_type": task_type,
            "goal": "比较两期并拆解",
            "expected_output": "对账证据",
            "steps": steps,
        }
    )
    return planner


def analysis_steps(metric=SALES, dimension="product_category", *, with_groups=True):
    args = {
        "metric_id": metric,
        "filters": FILTERS,
        "dimension": dimension,
        "baseline_time_range": JUNE,
        "current_time_range": JULY,
    }
    steps = []
    refs = {}
    for period, dates in (("baseline", JUNE), ("current", JULY)):
        for shape in ("total", "groups") if with_groups else ("total",):
            role = f"{period}_{shape}"
            steps.append(
                {
                    "step_id": role,
                    "tool_name": "query_data",
                    "purpose": "查询真实数据",
                    "arguments": {
                        "metric_id": metric,
                        "filters": FILTERS,
                        "time_range": dates,
                        "dimensions": [] if shape == "total" else [dimension],
                    },
                }
            )
            refs[role] = role
    steps.append(
        {
            "step_id": "analysis",
            "tool_name": "analyze_metric_change",
            "purpose": "计算与对账",
            "arguments": args | {"query_refs": refs},
            "depends_on": list(refs.values()),
        }
    )
    return steps


def run(dependencies, tmp_path, planner, *, limits=None, scenario="attribution"):
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite", limits=limits
    ) as agent:
        response = agent.run(scenario, "比较 2018 年 6 月和 7 月 SP 州销售额")
        snapshot = agent.graph.get_state({"configurable": {"thread_id": scenario}})
    return response, snapshot


def test_agent_resolves_four_same_turn_queries_without_model_math(
    dependencies, tmp_path, monkeypatch
):
    engine, _ = dependencies
    wrapped = Mock(wraps=engine.query_data)
    monkeypatch.setattr(engine, "query_data", wrapped)
    planner = planner_for(analysis_steps())
    response, saved = run(dependencies, tmp_path, planner)
    assert response.status == "success", response
    assert "80.80" in response.message
    assert wrapped.call_count == 4
    assert saved.values["sql_queries_used"] == 4
    assert [record.tool_name for record in response.tool_call_records] == [
        "query_data"
    ] * 4 + ["analyze_metric_change"]
    analysis = response.results[response.tool_call_records[-1].result_ref]
    assert analysis["delta"] == "80.80" and analysis["reconciliation"]["passed"]
    assert {item["query_step_id"] for item in analysis["evidence"]} == {
        "baseline_total",
        "current_total",
        "baseline_groups",
        "current_groups",
    }
    assert "groups" not in saved.values["evidence"][-1]
    planner.classify.assert_called_once()
    planner.build_task_plan.assert_called_once()
    context = planner.build_task_plan.call_args.args[0]
    assert context.contribution_dimensions["item_sales_aov"] == []
    assert "product_category" in context.contribution_dimensions[SALES]
    planner.build_query_plan.assert_not_called()


def test_agent_runs_two_period_comparison_for_nonadditive_metric(
    dependencies, tmp_path
):
    planner = planner_for(
        analysis_steps("item_sales_aov", with_groups=False), task_type="comparison"
    )
    response, saved = run(dependencies, tmp_path, planner)
    assert response.status == "success", response
    assert saved.values["sql_queries_used"] == 2
    analysis = response.results[response.tool_call_records[-1].result_ref]
    assert analysis["contribution_status"] == "unsupported"
    assert analysis["groups"] == [] and analysis["contribution_reason"]


@pytest.mark.parametrize(
    "violation",
    [
        "foreign_id",
        "missing_dependency",
        "wrong_period",
        "top_n_source",
        "raw_rows",
        "duplicate_roles",
        "non_query_tool",
    ],
)
def test_agent_rejects_unsafe_or_incomplete_references_before_queries(
    dependencies, tmp_path, violation
):
    steps = analysis_steps()
    analysis = steps[-1]
    if violation == "foreign_id":
        analysis["arguments"]["query_refs"]["baseline_total"] = "other_session"
    elif violation == "missing_dependency":
        analysis["depends_on"].remove("baseline_total")
    elif violation == "wrong_period":
        steps[0]["arguments"]["time_range"] = JULY
    elif violation == "top_n_source":
        steps[1]["arguments"]["limit"] = 1
    elif violation == "raw_rows":
        analysis["arguments"]["rows"] = [["fabricated", 42]]
    elif violation == "duplicate_roles":
        analysis["arguments"]["query_refs"]["baseline_total"] = "current_total"
    else:
        steps[0]["tool_name"] = "get_metric_definition"
        steps[0]["arguments"] = {"metric_id": SALES}
    response, _ = run(dependencies, tmp_path, planner_for(steps))
    assert response.status == "error"
    assert response.error.category == (
        "invalid_tool_arguments"
        if violation == "raw_rows"
        else "invalid_query_reference"
    )
    assert response.tool_call_records == []


def test_agent_rejects_analysis_when_sql_budget_is_too_small(dependencies, tmp_path):
    response, _ = run(
        dependencies,
        tmp_path,
        planner_for(analysis_steps()),
        limits=AgentLimits(max_sql_queries=3),
    )
    assert response.error.category == "resource_limit"
    assert response.tool_call_records == []


def test_attribution_requires_an_analysis_step(dependencies, tmp_path):
    response, _ = run(dependencies, tmp_path, planner_for(analysis_steps()[:-1]))
    assert response.error.category == "invalid_plan"
    assert response.tool_call_records == []


def test_analytical_query_repair_cannot_introduce_truncation(
    dependencies, tmp_path, monkeypatch
):
    from retail_insight_agent.query import QueryResult
    from retail_insight_agent.query.models import ErrorCategory, ToolError

    engine, _ = dependencies
    wrapped = Mock(
        return_value=QueryResult(
            status="error",
            error=ToolError(
                category=ErrorCategory.EXECUTION_FAILED, message="mock", retryable=True
            ),
        )
    )
    monkeypatch.setattr(engine, "query_data", wrapped)
    planner = planner_for(analysis_steps())
    planner.build_query_plan.return_value = '{"limit":1}'
    response, _ = run(dependencies, tmp_path, planner)
    assert response.error.category == "invalid_plan"
    assert wrapped.call_count == 1
    assert len(response.tool_call_records) == 1
