from decimal import Decimal
from types import SimpleNamespace as Box

import pytest

from retail_insight_agent.agent.models import AgentIssue
from retail_insight_agent.agent.planning import PlanningContext
from retail_insight_agent.evaluation.provider_pilot import (
    Budget,
    ProviderPlanner,
    endpoint_allowed,
)
from retail_insight_agent.query.models import ErrorCategory, QueryIssue


def _meter(requests=2, dollars="1"):
    return Budget(requests, Decimal(dollars), Decimal(1), Decimal(2))


def _reply(content, *, usage=None):
    return Box(usage=usage, choices=[Box(message=Box(content=content))])


def test_pilot_records_usage_caps_output_and_never_retries():
    calls = []

    def transport(**arguments):
        calls.append(arguments)
        return _reply(
            '{"task_type":"simple_query"}',
            usage=Box(prompt_tokens=500, completion_tokens=20),
        )

    meter = _meter(1)
    planner = ProviderPlanner(transport, "demo-test-model", {}, meter)
    assert planner.classify(PlanningContext("2018 年七月销售额", None))
    assert meter.usage == [
        {"source": "provider", "input_tokens": 500, "output_tokens": 20}
    ]
    assert calls[0]["max_tokens"] == 1200
    with pytest.raises(QueryIssue, match="budget"):
        planner.classify(PlanningContext("七月销售额", None))
    assert len(calls) == 1
    assert planner.stop_reason == ErrorCategory.QUOTA_ERROR


def test_missing_usage_stops_without_subsequent_requests():
    calls = []

    def transport(**arguments):
        calls.append(arguments)
        return _reply('{"task_type":"clarify"}')

    planner = ProviderPlanner(transport, "test", {}, _meter())
    with pytest.raises(QueryIssue, match="usage missing"):
        planner.classify(PlanningContext("销售额", None))
    with pytest.raises(QueryIssue, match="stopped"):
        planner.classify(PlanningContext("销售额", None))
    assert len(calls) == 1


def test_reject_unstructured_provider_reply_and_unapproved_endpoint():
    planner = ProviderPlanner(
        lambda **_: _reply(
            '{"task_type":"shell"}',
            usage=Box(prompt_tokens=100, completion_tokens=10),
        ),
        "test",
        {},
        _meter(),
    )
    with pytest.raises(AgentIssue):
        planner.classify(PlanningContext("销售额", None))
    assert endpoint_allowed("https://example.test/v1", "example.test")
    assert not endpoint_allowed("https://other.test/v1", "example.test")
    assert not endpoint_allowed("https://test@example.test/v1", "example.test")
    assert not endpoint_allowed("http://example.test/v1", "example.test")


def test_shared_budget_survives_restart_and_stops_on_unverified_usage(tmp_path):
    from retail_insight_agent.evaluation.pilot_ledger import PilotLedger

    path = tmp_path / "approved.sqlite"
    limits = {
        "max_requests": 2,
        "max_tokens": 10_000,
        "max_usd": Decimal("0.5"),
        "scope": "test",
    }
    first = PilotLedger(path, **limits)
    ticket = first.reserve(4000, Decimal("0.2"))
    with pytest.raises(QueryIssue, match="unverified"):
        PilotLedger(path, **limits).reserve(1, Decimal("0.01"))
    first.complete(ticket)
    next_batch = PilotLedger(path, **limits)
    with pytest.raises(QueryIssue, match="limit"):
        next_batch.reserve(6500, Decimal("0.2"))
    with pytest.raises(QueryIssue, match="limit"):
        next_batch.reserve(1000, Decimal("0.4"))
    next_batch.complete(next_batch.reserve(6000, Decimal("0.3")))
    with pytest.raises(QueryIssue, match="limit"):
        next_batch.reserve(1, Decimal("0.01"))
    with pytest.raises(ValueError, match="authorization differs"):
        PilotLedger(path, **(limits | {"max_requests": 3}))


def test_trace_omits_unregistered_arguments_and_raw_filter_values():
    from retail_insight_agent.evaluation.business_trace import _plan_fields

    summary = _plan_fields(
        "build_task_plan",
        {
            "steps": [
                {"tool_name": "private-action", "arguments": {"key": "private-token"}},
                {
                    "tool_name": "query_data",
                    "arguments": {
                        "metric_id": "item_sales_amount",
                        "raw_secret": "private-token",
                        "filters": [
                            {"field": "customer_state", "operator": "eq", "value": "SP"}
                        ],
                    },
                },
            ]
        },
        model=True,
    )
    assert summary["steps"] == [
        {"tool_name": "unregistered", "arguments": {}},
        {
            "tool_name": "query_data",
            "arguments": {
                "metric_id": "item_sales_amount",
                "filters": [{"field": "customer_state", "operator": "eq"}],
            },
        },
    ]


def test_reconciliation_releases_only_verified_headroom_and_preserves_shared_cap(
    tmp_path,
):
    from retail_insight_agent.evaluation.pilot_ledger import PilotLedger

    ledger = PilotLedger(
        tmp_path / "meter.sqlite",
        max_requests=3,
        max_tokens=8000,
        max_usd=Decimal(1),
        scope="both modes",
    )
    first = ledger.reserve(7200, Decimal(".04"))
    with pytest.raises(QueryIssue):
        ledger.reserve(1, Decimal(".01"))
    ledger.complete(first, tokens=1000, usd=Decimal(".01"))
    assert ledger.totals() == (1, 1000, Decimal(".01"), False)
    with pytest.raises(QueryIssue):
        ledger.reserve(7200, Decimal(".04"))
    next_call = ledger.reserve(7000, Decimal(".04"))
    with pytest.raises(QueryIssue):
        ledger.complete(next_call, tokens=7001, usd=Decimal(".04"))
    assert ledger.totals()[-1]
