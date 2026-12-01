"""Run read-only dialogue diagnostics against FastAPI, LangGraph and real Olist."""

import argparse
import json
import os
import secrets
import tempfile
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from retail_insight_agent.api.application import create_app
from retail_insight_agent.api.local_planner import resolve_query_follow_up
from retail_insight_agent.api.main import local_runtime
from retail_insight_agent.evaluation.business_trace import TracedAgent, TracedPlanner
from retail_insight_agent.evaluation.provider_pilot import Budget

HERE = Path(__file__).resolve().parent


class ContextTrace(TracedPlanner):
    def __getattr__(self, name):
        return getattr(self.delegate, name)

    def classify(self, context):
        self.classifier_input = {
            "effective_message": context.message,
            "pending_question": context.pending_question,
            "previous_plan": context.previous_plan.model_dump(mode="json")
            if context.previous_plan
            else None,
        }
        return super().classify(context)


class AuditAgent(TracedAgent):
    def __getattr__(self, name):
        return getattr(self.agent, name)


@contextmanager
def runtime():
    with local_runtime() as (agent, artifacts, chart):
        planner = ContextTrace(agent.workflow.planner)
        agent.workflow.planner = planner
        yield AuditAgent(agent, planner, salt=secrets.token_bytes(32)), artifacts, chart


def create(client):
    return client.post("/sessions").json()


def headers(session):
    return {"X-Session-Token": session["session_token"]}


def post_and_poll(client, session, question):
    session_id = session["session_id"]
    reply = client.post(
        "/chat",
        headers=headers(session),
        json={"session_id": session_id, "message": question},
    )
    reply.raise_for_status()
    request_id = reply.json()["request_id"]
    end = monotonic() + 30
    while monotonic() < end:
        reply = client.get(
            f"/sessions/{session_id}/requests/{request_id}", headers=headers(session)
        )
        reply.raise_for_status()
        data = reply.json()
        if data["status"] != "running":
            return data
        sleep(0.03)
    raise TimeoutError(question)


def expected_period(period):
    start = date.fromisoformat(period + ("-01" if len(period) == 7 else "-01-01"))
    if len(period) == 4:
        end = date(start.year + 1, 1, 1)
    else:
        end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return {"start": str(start), "end": str(end)}


def score(expected, reply, trace):
    checks = {"status": reply["status"] == expected["status"]}
    if expected["status"] == "needs_clarification" or expected.get("no_sql"):
        checks["no_sql"] = trace["sql_calls"] == 0
    for key, value in expected.items():
        if key == "answer_contains":
            checks[key] = value in reply["answer"]
        if key == "dimension":
            actual = (trace["effective_query_plan"] or {}).get("dimensions")
            checks[key] = actual == ([value] if value else [])
        if key == "period":
            checks[key] = (reply.get("evidence") or {}).get("time_ranges") == [
                expected_period(value)
            ]
        if key == "state":
            filters = (reply.get("evidence") or {}).get("filters", [])
            checks[key] = {
                "field": "customer_state",
                "operator": "eq",
                "value": value,
            } in filters
        if key == "rows":
            checks[key] = len((reply.get("table") or {}).get("rows", [])) == value
        if key == "metric":
            checks[key] = (reply.get("evidence") or {}).get("metric_id") == value
        if key == "no_filters":
            checks[key] = (reply.get("evidence") or {}).get("filters") == []
    return checks


def run(output):
    cases = [
        json.loads(line) for line in (HERE / "cases.jsonl").read_text().splitlines()
    ]
    app = create_app(runtime, resolve_follow_up=resolve_query_follow_up)
    with TestClient(app) as client:
        for case in cases:
            session = create(client)
            agent = app.state.sessions.agent
            for turn, expected in enumerate(case["turns"], 1):
                if expected.get("fresh_session"):
                    session = create(client)
                question = expected["q"]
                reply = post_and_poll(client, session, question)
                trace = agent.trace(reply)
                record = {
                    "case_id": case["id"],
                    "group": case["group"],
                    "turn": turn,
                    "question": question,
                    "answer": reply["answer"],
                    "classifier_input": agent.planner.classifier_input
                    if any(
                        item["stage"] == "classify_task" for item in trace["planning"]
                    )
                    else None,
                    "checkpoint_summary_after": agent.last[0].state.get(
                        "conversation_summary"
                    ),
                    "checkpoint_pending_after": agent.last[0].state.get(
                        "conversation_pending_scope"
                    ),
                    "api_pending_after": app.state.sessions.data[
                        session["session_id"]
                    ].pending_question,
                    "checks": score(expected, reply, trace),
                    "trace": trace,
                }
                print(json.dumps(record, ensure_ascii=False), file=output)
        session = create(client)
        first = post_and_poll(client, session, "2018 年 7 月各州的商品销售额")
    with TestClient(app) as client:
        path = f"/sessions/{session['session_id']}/history"
        history_status = client.get(path, headers=headers(session)).status_code
        agent = app.state.sessions.agent
        state = agent.agent.graph.get_state(
            {"configurable": {"thread_id": session["session_id"]}}
        ).values
        restored = agent.run(session["session_id"], "只看前五名")
        print(
            json.dumps(
                {
                    "diagnostic": "restart",
                    "before_api_status": first["status"],
                    "after_api_history_http": history_status,
                    "same_thread_checkpoint_found": bool(
                        state.get("conversation_summary")
                    ),
                    "after_direct_agent_status": restored.status,
                    "after_direct_agent_limit": (restored.business_context or {}).get(
                        "limit"
                    ),
                },
                ensure_ascii=False,
            ),
            file=output,
        )


def replay_model_boundary(output):
    """Return canned structured Intent replies at the transport seam."""
    replies = iter(
        [
            {"task_type": "clarify", "clarification_question": "请提供查询时间。"},
            {
                "task_type": "simple_query",
                "metric_id": "item_sales_amount",
                "time_range": expected_period("2018-08"),
            },
            {
                "metric_id": "item_sales_amount",
                "time_range": expected_period("2018-08"),
                "dimensions": ["customer_state"],
            },
        ]
    )
    captured = []

    def complete(**body):
        payload = json.loads(body["messages"][1]["content"])
        captured.append(
            {
                key: payload[key]
                for key in (
                    "question",
                    "pending_question",
                    "previous",
                    "approved_query_scope",
                )
            }
            | {"schema": payload["schema"]["title"]}
        )
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=200, completion_tokens=30),
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(next(replies)))
                )
            ],
        )

    @contextmanager
    def client():
        yield SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=complete))
        )

    provider = SimpleNamespace(model="mock-transport", provider="qwen", client=client)
    budget = Budget(8, Decimal(1), Decimal(1), Decimal(1))
    with patch(
        "retail_insight_agent.api.main.runtime_provider",
        return_value=(provider, budget),
    ):
        app = create_app(runtime, resolve_follow_up=resolve_query_follow_up)
        with TestClient(app) as api:
            session = create(api)
            for question in ("查询各个州的销售额", "2018年8月"):
                first_request = len(captured)
                reply = post_and_poll(api, session, question)
                agent = app.state.sessions.agent
                trace = agent.trace(reply)
                trace.pop("token_usage")
                trace.pop("provider_events")
                print(
                    json.dumps(
                        {
                            "kind": "mock_transport",
                            "question": question,
                            "provider_input": captured[first_request:],
                            "trace": trace,
                            "api_pending_after": app.state.sessions.data[
                                session["session_id"]
                            ].pending_question,
                            "real_provider_requests": 0,
                        },
                        ensure_ascii=False,
                    ),
                    file=output,
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model-replay", action="store_true")
    args = parser.parse_args()
    os.environ["RETAIL_PLANNER_MODE"] = "local"
    os.environ.pop("RETAIL_DATABASE", None)
    os.environ.pop("RETAIL_INDEX_DIR", None)
    with tempfile.TemporaryDirectory(prefix="retail-dialogue-audit-") as tmp:
        os.environ["RETAIL_CHECKPOINT"] = str(Path(tmp) / "chatbi.sqlite")
        with args.output.open("x", encoding="utf-8") as output:
            (replay_model_boundary if args.model_replay else run)(output)
