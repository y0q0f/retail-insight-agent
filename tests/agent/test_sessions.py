import json
from unittest.mock import Mock

from langsmith.utils import tracing_is_enabled

from retail_insight_agent.agent import open_agent

JULY = {"start": "2018-07-01", "end": "2018-08-01"}
JUNE = {"start": "2018-06-01", "end": "2018-07-01"}
BASE = {
    "metric_id": "item_sales_amount",
    "time_range": JULY,
    "dimensions": ["customer_state"],
}


def planners(intent, patches):
    planner = Mock()
    planner.classify.return_value = json.dumps(intent)
    planner.build_query_plan.side_effect = [json.dumps(patch) for patch in patches]
    return planner


def test_sqlite_reopens_with_business_context_and_no_raw_history(
    dependencies, tmp_path
):
    database = tmp_path / "state.sqlite"
    initial = planners({"task_type": "simple_query"}, [BASE])
    with open_agent(*dependencies, initial, checkpoint_path=database) as agent:
        first = agent.run("first", "七月各州商品销售额 原问题私有标记")
        assert first.status == "success"
        checkpoints = list(
            agent.graph.get_state_history({"configurable": {"thread_id": "first"}})
        )
    assert database.is_file()
    history = repr([snapshot.values for snapshot in checkpoints])
    assert "原问题私有标记" not in history
    assert "'rows'" not in history

    follow_up = planners(
        {"task_type": "simple_query", "context_mode": "follow_up"},
        [
            {"filters": [{"field": "customer_state", "operator": "eq", "value": "SP"}]},
            {"dimensions": ["product_category"]},
            {"time_range": JUNE},
        ],
    )
    with open_agent(*dependencies, follow_up, checkpoint_path=database) as agent:
        second = agent.run("first", "只看 SP 州")
        third = agent.run("first", "再按类目拆分")
        fourth = agent.run("first", "时间改成 6 月")
        isolated = agent.run("another", "也只看 SP")
        reset = agent.run("first", "重新开始。")
        after = agent.run("first", "再按类目拆分")

    assert second.status == third.status == fourth.status == "success"
    assert second.business_context["time_range"] == JULY
    assert second.business_context["filters"][0]["value"] == "SP"
    assert third.business_context["dimensions"] == [
        "customer_state",
        "product_category",
    ]
    assert fourth.business_context["time_range"] == JUNE
    assert fourth.business_context["dimensions"] == third.business_context["dimensions"]
    assert fourth.business_context["filters"] == second.business_context["filters"]
    assert isolated.status == after.status == "needs_clarification"
    assert not isolated.tool_call_records and not after.tool_call_records
    assert reset.route == "reset" and reset.business_context is None
    assert follow_up.build_query_plan.call_count == 3


def test_clarification_text_is_returned_without_persisting_echo(dependencies, tmp_path):
    marker = "原文澄清私有标记"
    planner = planners({"task_type": "clarify", "clarification_question": marker}, [])
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        response = agent.run("session", marker)
        checkpoints = list(
            agent.graph.get_state_history({"configurable": {"thread_id": "session"}})
        )
    assert response.message == marker
    assert marker not in repr([snapshot.values for snapshot in checkpoints])


def test_external_tracing_is_disabled_in_planner_worker(
    dependencies, tmp_path, monkeypatch
):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    planner = planners({"task_type": "simple_query"}, [BASE])

    def classify(context):
        assert not tracing_is_enabled()
        return '{"task_type":"simple_query"}'

    planner.classify.side_effect = classify
    with open_agent(
        *dependencies, planner, checkpoint_path=tmp_path / "state.sqlite"
    ) as agent:
        assert agent.run("session", "七月销售额").status == "success"
