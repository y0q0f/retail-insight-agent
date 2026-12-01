"""Evaluation-only observation of the unmodified local chat execution path."""

import json
from hashlib import sha256
from hmac import digest
from time import monotonic

from ..agent.tools import ToolRegistry
from ..query.models import ErrorCategory
from .provider_pilot import TOOL_GUIDANCE
from .scoring import Observation


class TracedPlanner:
    """Record the injected planner output independently of evaluation expectations."""

    def __init__(self, planner):
        self.delegate = planner
        self.events = []
        self.max_model_calls = getattr(planner, "max_model_calls", None)
        self.review_enabled = getattr(planner, "review_enabled", False)
        self.requires_query_scope = getattr(planner, "requires_query_scope", False)

    def _capture(self, stage, raw):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed = {}
        self.events.append((stage, parsed))
        return raw

    def classify(self, context):
        return self._capture("classify_task", self.delegate.classify(context))

    def build_query_plan(self, context):
        stage = "repair_query" if context.repair_step else "build_query_plan"
        return self._capture(stage, self.delegate.build_query_plan(context))

    def build_task_plan(self, context):
        return self._capture("build_task_plan", self.delegate.build_task_plan(context))

    def review_evidence(self, context):
        return self._capture("review_evidence", self.delegate.review_evidence(context))


class TracedAgent:
    def __init__(self, agent, planner, *, salt):
        self.agent = agent
        self.planner = planner
        self.salt = salt
        self.last = None
        self.uses_model = agent.uses_model

    def run(self, session_id, message, *, on_progress=None, pending_question=None):
        self.planner.events.clear()
        budget = getattr(self.planner.delegate, "budget", None)
        before = budget.reservations if budget else 0
        usage_start = len(budget.usage) if budget else 0
        provider_start = len(self.planner.delegate.events) if budget else 0
        started = monotonic()
        result = self.agent.run(
            session_id,
            message,
            on_progress=on_progress,
            pending_question=pending_question,
        )
        state = self.agent.graph.get_state(
            {"configurable": {"thread_id": session_id}}
        ).values
        if state.get("request_id") != result.request_id:
            state = {}
        self.last = (
            Observation(result, state),
            list(self.planner.events),
            round((monotonic() - started) * 1000, 3),
        )
        if budget and result.error and result.error.category == "timeout":
            self.planner.delegate.stop_reason = ErrorCategory.TIMEOUT
        self.model_calls = budget.reservations - before if budget else 0
        self.token_usage = budget.usage[usage_start:] if budget else None
        self.provider_events = (
            self.planner.delegate.events[provider_start:] if budget else []
        )
        return result

    def trace(self, api_reply):
        observed, events, elapsed = self.last
        response, state = observed.response, observed.state
        tools = []
        for tool in response.tool_call_records:
            raw = response.results.get(tool.result_ref or "", {})
            sql = raw.get("executed_sql")
            tools.append(
                {
                    "step_id": tool.step_id,
                    "tool": tool.tool_name,
                    "parameters": tool.arguments,
                    "status": tool.status,
                    "error": tool.error_category,
                    "elapsed_ms": tool.elapsed_ms,
                    "sql_sha256": sha256(sql.encode()).hexdigest() if sql else None,
                    "rows": raw.get("row_count"),
                    **({"parameterized_sql": sql} if self.uses_model and sql else {}),
                }
            )
        return {
            "api_request_id": api_reply["request_id"],
            "agent_request_id": response.request_id,
            "session_hash": digest(
                self.salt, response.session_id.encode(), "sha256"
            ).hex(),
            "route": response.route,
            "intent": state.get("intent"),
            "status": response.status,
            "error": response.error.category if response.error else None,
            "planning": [
                {"stage": stage, **_plan_fields(stage, plan, model=self.uses_model)}
                for stage, plan in events
            ],
            "effective_query_plan": (
                _redact_filters(state["query_plan"])
                if self.uses_model and state.get("query_plan")
                else state.get("query_plan")
            ),
            "validated_task_steps": state.get("task_plan", []),
            "knowledge_ids": response.retrieved_context_ids,
            "sql_calls": state.get("sql_queries_used", 0),
            "tools": tools,
            "api_status": api_reply["status"],
            **(
                {
                    "answer": api_reply.get("answer"),
                    "delivery_formats": [
                        item["format"] for item in api_reply.get("artifacts", [])
                    ],
                    "chart_status": (api_reply.get("chart") or {}).get("status"),
                }
                if self.uses_model
                else {}
            ),
            "progress": api_reply["task_progress"],
            "agent_elapsed_ms": elapsed,
            "model_calls": self.model_calls,
            "token_usage": self.token_usage,
            "planner_source": "model" if self.uses_model else "local",
            "local_fallback": False,
            "provider_events": self.provider_events,
            "parameter_provenance": _redact_provenance(response.parameter_provenance),
        }


def _redact_provenance(records):
    result = {}
    for key, record in records.items():
        if key == "filter:seller_id":
            result[key] = {
                field: value for field, value in record.items() if field != "value"
            }
        elif "source" in record:
            result[key] = record
        else:
            result[key] = _redact_provenance(record)
    return result


def _redact_filters(plan):
    if not isinstance(plan.get("filters"), list):
        return plan
    return plan | {
        "filters": [
            {key: item[key] for key in ("field", "operator") if key in item}
            for item in plan["filters"]
            if isinstance(item, dict)
        ]
    }


def _safe_task_step(step):
    tool = step.get("tool_name")
    arguments = step.get("arguments") or {}
    allowed = ToolRegistry.input_models.get(tool)
    if tool not in TOOL_GUIDANCE:
        return step | {"tool_name": "unregistered", "arguments": {}}
    fields = (
        allowed.model_fields
        if allowed
        else {"source_step_id", "format", "kind", "x_field", "y_field"}
    )
    return step | {
        "arguments": _redact_filters(
            {
                key: value
                for key, value in arguments.items()
                if key in fields and key != "question"
            }
        )
    }


def _plan_fields(stage, plan, *, model=False):
    if stage == "classify_task":
        return {
            key: plan[key]
            for key in (
                "task_type",
                "context_mode",
                "metric_id",
                "time_range",
                "replace_dimensions",
                "replace_filters",
            )
            if key in plan
        }
    if stage == "build_task_plan":
        return {
            "task_type": plan.get("task_type"),
            "steps": [
                _safe_task_step(step) if model else step
                for original in plan.get("steps", [])
                for step in [
                    {
                        key: original[key]
                        for key in ("step_id", "tool_name", "arguments", "depends_on")
                        if key in original
                    }
                ]
            ],
        }
    fields = {
        key: value for key, value in plan.items() if key != "clarification_question"
    }
    return _redact_filters(fields) if model else fields
