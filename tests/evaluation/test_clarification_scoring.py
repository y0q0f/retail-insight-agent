from types import SimpleNamespace

import pytest

from retail_insight_agent.evaluation.business_dataset import Contract
from retail_insight_agent.evaluation.business_score import diagnose, score


@pytest.mark.parametrize(
    ("context_mode", "route", "answer", "sql_calls", "failure"),
    [
        ("follow_up", "clarify", "当前没有可继承的范围。", 0, None),
        ("follow_up", "clarify", "本地演示支持查询七月。", 0, "routing"),
        ("follow_up", "short", "当前没有可继承的范围。", 0, "routing"),
        ("follow_up", "clarify", "当前没有可继承的范围。", 1, "sql_data"),
        ("new", "clarify", "当前没有可继承的范围。", 0, "intent"),
    ],
)
def test_intent_routing_and_sql_scored_independently(
    context_mode, route, answer, sql_calls, failure
):
    expected = Contract(
        behavior="clarify", route="clarify", queries=[], tools=[], terms=["继承"]
    )
    observation = SimpleNamespace(
        response=SimpleNamespace(route=route, tool_call_records=[]),
        state={"intent": "simple_query", "sql_queries_used": sql_calls},
    )
    events = [
        ("classify_task", {"task_type": "simple_query", "context_mode": context_mode})
    ]
    actual = score(
        None,
        expected,
        {},
        "",
        observation,
        events,
        {"status": "needs_clarification", "answer": answer},
        None,
    )
    assert diagnose(actual) == failure
