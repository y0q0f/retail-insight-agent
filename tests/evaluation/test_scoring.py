from decimal import Decimal

from retail_insight_agent.agent import AgentResponse
from retail_insight_agent.evaluation.dataset import ExpectedTurn
from retail_insight_agent.evaluation.scoring import Observation, rows_match, score_turn


def test_rank_checks_order_exact_values_and_null():
    columns = ["member", "amount"]
    items = [["SP", "19.80"], ["RJ", None]]
    inputs = columns, ["amount"], Decimal(0)
    assert rows_match(items, [["SP", 19.8], ["RJ", None]], *inputs)
    assert not rows_match(items, list(reversed(items)), *inputs)
    assert not rows_match(items, [["SP", "19.81"], ["RJ", None]], *inputs)
    assert not rows_match(items, [["SP", 19.8], ["RJ", 0]], *inputs)


def test_clarification_checks_sql_and_current_turn_state():
    target = ExpectedTurn(
        intent="clarify",
        route="clarify",
        status="needs_clarification",
        error="semantic_ambiguity",
        tools=[],
        business_sql_calls=0,
    )
    response = AgentResponse(
        session_id="s",
        request_id="request",
        route="clarify",
        status="needs_clarification",
        message="请补充指标。",
        error={"category": "semantic_ambiguity", "message": "请补充指标。"},
    )
    state = {"intent": "clarify", "sql_queries_used": 0}
    assert all(score_turn(target, Observation(response, state)).values())
    assert not score_turn(
        target, Observation(response, state | {"sql_queries_used": 1})
    )["business_sql"]
    unexpected = response.model_copy(
        update={"results": {"leak": {"executed_sql": "SELECT 1"}}}
    )
    assert not score_turn(target, Observation(unexpected, state))["business_sql"]
