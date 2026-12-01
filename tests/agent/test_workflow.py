import json
from threading import Event
from unittest.mock import Mock

import pytest

from retail_insight_agent.agent import AgentLimits, open_agent
from retail_insight_agent.query import QueryResult
from retail_insight_agent.query.models import ErrorCategory, QueryIssue, ToolError

JULY = {"start": "2018-07-01", "end": "2018-08-01"}
JUNE = {"start": "2018-06-01", "end": "2018-07-01"}
SP = {"field": "customer_state", "operator": "eq", "value": "SP"}
METRIC = "item_sales_amount"
BASE = {"metric_id": METRIC, "time_range": JULY}


def mocked(task_type="simple_query", *, query=None, pieces=None, **intent):
    planner = Mock()
    planner.classify.return_value = json.dumps({"task_type": task_type, **intent})
    planner.build_query_plan.return_value = json.dumps(
        query if query is not None else BASE
    )
    planner.build_task_plan.return_value = json.dumps(
        {
            "task_type": task_type,
            "goal": "比较两期",
            "expected_output": "分项数据",
            "steps": pieces or [],
        }
    )
    return planner


def step(step_id, name, args, *, after=()):
    return {
        "step_id": step_id,
        "tool_name": name,
        "arguments": args,
        "purpose": "获取证据",
        "depends_on": list(after),
    }


def two_queries():
    return [
        step("june", "query_data", BASE | {"time_range": JUNE, "filters": [SP]}),
        step("july", "query_data", BASE | {"filters": [SP]}, after=["june"]),
    ]


def test_simple_query_uses_short_path(dependencies, tmp_path):
    planner = mocked(
        query=BASE
        | {
            "dimensions": ["customer_state"],
            "order_by": [{"field": METRIC, "direction": "desc"}],
            "limit": 5,
        }
    )
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("sp", "2018 年 7 月各州商品销售额前五")
    assert response.status == "success", response
    assert response.route == "short"
    assert [item.tool_name for item in response.tool_call_records] == [
        "retrieve_knowledge",
        "query_data",
    ]
    assert next(iter(response.results.values()))["rows"] == [["SP", "90.90"]]
    planner.build_task_plan.assert_not_called()
    knowledge = planner.build_query_plan.call_args.args[0].knowledge
    assert any(document["doc_id"] == f"metric:{METRIC}" for document in knowledge)


def test_multi_routes_multiple_distinct_queries_and_tools(dependencies, tmp_path):
    pieces = [
        step("definition", "get_metric_definition", {"metric_id": METRIC}),
        step(
            "rules",
            "retrieve_knowledge",
            {"question": "销售额口径", "kind": "rule"},
            after=["definition"],
        ),
        *two_queries(),
    ]
    planner = mocked("comparison", pieces=pieces)
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run(
            "sp", "分别查询 2018 年 6 月和 7 月 SP 州销售额，并给出口径"
        )
        snapshot = agent.graph.get_state({"configurable": {"thread_id": "sp"}})
    assert response.status == "success", response
    assert response.route == "multi"
    assert [item.step_id for item in response.tool_call_records] == [
        "definition",
        "rules",
        "june",
        "july",
    ]
    assert [data["rows"] for data in response.results.values() if "rows" in data] == [
        [["10.10"]],
        [["90.90"]],
    ]
    assert len(snapshot.values["step_results"]) == 4
    assert [item["step_id"] for item in snapshot.values["evidence"]] == [
        "definition",
        "rules",
        "june",
        "july",
    ]
    assert response.business_context is None
    planner.build_query_plan.assert_not_called()
    assert set(planner.build_task_plan.call_args.args[0].tool_schemas) == {
        "retrieve_knowledge",
        "get_metric_definition",
        "query_data",
        "analyze_metric_change",
    }


def test_definition_is_available_without_sql(dependencies, tmp_path):
    planner = mocked("definition", metric_id=METRIC)
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("one", "销售额包含运费吗")
    assert response.route == "definition"
    assert response.status == "success"
    assert [item.tool_name for item in response.tool_call_records] == [
        "get_metric_definition"
    ]
    assert next(iter(response.results.values()))["definition"]["unit"] == "BRL"


@pytest.mark.parametrize("name", ["create_chart", "export_report", "unknown"])
def test_unregistered_tools_are_rejected_at_preflight(dependencies, tmp_path, name):
    planner = mocked("comparison", pieces=[*two_queries(), step("extra", name, {})])
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("a", "比较销售额")
    assert response.error.category == "unknown_tool"
    assert response.tool_call_records == []
    assert response.results == {}


@pytest.mark.parametrize(
    ("limits", "pieces", "category"),
    [
        (AgentLimits(max_steps=1), two_queries(), "resource_limit"),
        (AgentLimits(max_tool_calls=1), two_queries(), "resource_limit"),
        (AgentLimits(max_sql_queries=1), two_queries(), "resource_limit"),
        (
            AgentLimits(),
            [step("one", "query_data", BASE | {"sql": "reserved"})],
            "plan_parse_failed",
        ),
        (AgentLimits(), [step("one", "query_data", BASE)], "invalid_plan"),
    ],
)
def test_preflight_validates_all_steps_before_dispatch(
    dependencies, tmp_path, limits, pieces, category
):
    planner = mocked("comparison", pieces=pieces)
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite", limits=limits
    ) as agent:
        response = agent.run("a", "分别查两期")
    assert response.error.category == category
    assert response.tool_call_records == []


@pytest.mark.parametrize("task", ["report", "clarify"])
def test_unsupported_or_ambiguous_task_stops_before_any_tool(
    dependencies, tmp_path, task
):
    planner = mocked(task)
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("a", "请求")
    assert response.status == ("needs_clarification" if task == "clarify" else "error")
    assert not response.tool_call_records


def test_empty_result_is_a_normal_turn_with_context(dependencies, tmp_path):
    planner = mocked(
        query=BASE
        | {"filters": [{"field": "customer_state", "operator": "eq", "value": "RJ"}]}
    )
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("a", "七月 RJ 州销售额")
    assert response.status == "empty"
    assert response.error is None
    assert response.business_context["filters"][0]["value"] == "RJ"


def test_exception_is_sanitized_and_future_steps_stop(
    dependencies, tmp_path, monkeypatch
):
    engine, _ = dependencies
    query = Mock(side_effect=RuntimeError("private error content"))
    monkeypatch.setattr(engine, "query_data", query)
    planner = mocked("comparison", pieces=two_queries())
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("a", "查两期")
    query.assert_called_once()
    assert response.error.category == "tool_exception"
    assert "private error content" not in response.model_dump_json()


def test_tool_timeout_stops_dispatch(dependencies, tmp_path, monkeypatch):
    engine, _ = dependencies
    entered = Event()
    released = Event()

    def delayed(plan):
        entered.set()
        released.wait(timeout=2)
        return QueryResult(status="error")

    query = Mock(side_effect=delayed)
    monkeypatch.setattr(engine, "query_data", query)
    planner = mocked("comparison", pieces=two_queries())
    try:
        with open_agent(
            *dependencies,
            planner,
            checkpoint_path=tmp_path / "state.sqlite",
            limits=AgentLimits(timeout_seconds=0.35),
        ) as agent:
            response = agent.run("a", "查两期")
        assert entered.is_set()
        query.assert_called_once()
        assert response.error.category == "timeout"
        assert response.tool_call_records[-1].error_category == "timeout"
    finally:
        released.set()


@pytest.mark.parametrize("sql_budget", [1, 2])
def test_repair_limited_by_budget_and_stops_after_one_retry(
    dependencies, tmp_path, monkeypatch, sql_budget
):
    engine, _ = dependencies
    failure = QueryResult(
        status="error",
        error=ToolError(
            category=ErrorCategory.EXECUTION_FAILED, message="mock", retryable=True
        ),
    )
    query = Mock(return_value=failure)
    monkeypatch.setattr(engine, "query_data", query)
    planner = mocked()
    with open_agent(
        *dependencies,
        planner,
        checkpoint_path=tmp_path / "state.sqlite",
        limits=AgentLimits(max_sql_queries=sql_budget),
    ) as agent:
        result = agent.run("a", "七月销售额")
    assert query.call_count == sql_budget
    assert planner.build_query_plan.call_count == sql_budget
    assert result.error.category == (
        "resource_limit" if sql_budget == 1 else "execution_failed"
    )
    if sql_budget == 2:
        assert planner.build_query_plan.call_args.args[0].repair_step == "query"


def test_successful_repair_reuses_phase03_query(dependencies, tmp_path, monkeypatch):
    engine, _ = dependencies
    actual = engine.query_data
    failure = QueryResult(
        status="error",
        error=ToolError(
            category=ErrorCategory.EXECUTION_FAILED, message="mock", retryable=True
        ),
    )
    query = Mock(side_effect=[failure, actual(BASE)])
    monkeypatch.setattr(engine, "query_data", query)
    planner = mocked()
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        result = agent.run("a", "七月销售额")
    assert result.status == "success", result
    assert [item.status for item in result.tool_call_records] == [
        "success",
        "error",
        "success",
    ]
    assert len(result.results) == 1


def test_planner_authentication_stops_without_retry(dependencies, tmp_path):
    planner = mocked()
    planner.classify.side_effect = QueryIssue(
        ErrorCategory.AUTHENTICATION_ERROR, "private error"
    )
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("a", "七月销售额")
    assert response.error.category == "authentication_error"
    assert not response.tool_call_records
    assert "private error" not in response.model_dump_json()


def test_task_plan_clarification_dispatches_no_tool(dependencies, tmp_path):
    planner = mocked("comparison", pieces=two_queries())
    plan = json.loads(planner.build_task_plan.return_value)
    plan["clarification_question"] = "需要比较哪两个月？"
    planner.build_task_plan.return_value = json.dumps(plan)
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        result = agent.run("one", "查两期销售额")
    assert result.status == "needs_clarification"
    assert result.message == plan["clarification_question"]
    assert result.tool_call_records == []


def test_result_size_budget_drops_result_and_stops(dependencies, tmp_path):
    planner = mocked("definition", metric_id=METRIC)
    limits = AgentLimits(max_result_bytes=10)
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite", limits=limits
    ) as agent:
        result = agent.run("one", "销售额口径")
    assert result.error.category == "resource_limit"
    assert len(result.tool_call_records) == 1
    assert result.results == {}


def test_invalid_tool_output_stops_remaining_steps(dependencies, tmp_path, monkeypatch):
    engine, _ = dependencies
    query = Mock(
        return_value=QueryResult(status="success", metric_id=METRIC, row_count=2)
    )
    monkeypatch.setattr(engine, "query_data", query)
    planner = mocked("comparison", pieces=two_queries())
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        result = agent.run("one", "查两期")
    assert result.error.category == "invalid_tool_result"
    query.assert_called_once()


def test_repair_budget_exhaustion_preserves_completed_result(
    dependencies, tmp_path, monkeypatch
):
    engine, _ = dependencies
    failure = QueryResult(
        status="error",
        error=ToolError(
            category=ErrorCategory.EXECUTION_FAILED, message="mock", retryable=True
        ),
    )
    june = BASE | {"time_range": JUNE, "filters": [SP]}
    query = Mock(side_effect=[failure, engine.query_data(june)])
    monkeypatch.setattr(engine, "query_data", query)
    planner = mocked("comparison", query={}, pieces=two_queries())
    with open_agent(
        *dependencies,
        planner,
        checkpoint_path=tmp_path / "state.sqlite",
        limits=AgentLimits(max_sql_queries=2),
    ) as agent:
        result = agent.run("a", "查两期")
    assert result.error.category == "resource_limit"
    assert query.call_count == 2
    assert [record.step_id for record in result.tool_call_records] == ["june", "june"]
    assert next(iter(result.results.values()))["rows"] == [["10.10"]]
