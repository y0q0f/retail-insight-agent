"""Compare actual Agent output to a frozen reference without re-executing either SQL."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import uuid4

from ..agent import Agent, AgentResponse
from .dataset import EvalCase, ExpectedTurn
from .mock import ScriptedPlanner
from .score_delivery import check_delivery


class ReadArtifact(Protocol):
    def __call__(
        self, session_id: str, artifact_id: str
    ) -> tuple[object, bytes, str]: ...


@dataclass(frozen=True)
class Observation:
    response: AgentResponse
    state: dict

    def result(self, step: str) -> dict:
        records = [
            record
            for record in self.response.tool_call_records
            if record.step_id == step
        ]
        if len(records) != 1:
            return {}
        return self.response.results.get(records[0].result_ref or "", {})


def observe_turn(agent: Agent, session_id: str, question: str) -> Observation:
    response = agent.run(session_id, question)
    state = agent.graph.get_state({"configurable": {"thread_id": session_id}}).values
    return Observation(
        response, state if state.get("request_id") == response.request_id else {}
    )


def number_matches(expected, actual, tolerance: Decimal) -> bool:
    if expected is None or actual is None:
        return expected is actual
    if isinstance(expected, bool) or isinstance(actual, bool):
        return False
    try:
        target, measured = Decimal(str(expected)), Decimal(str(actual))
        return (
            target.is_finite()
            and measured.is_finite()
            and abs(target - measured) <= tolerance
        )
    except (InvalidOperation, ValueError):
        return False


def rows_match(expected_rows, actual_rows, columns, numeric_columns, tolerance) -> bool:
    if not isinstance(actual_rows, list) or len(expected_rows) != len(actual_rows):
        return False
    if any(len(row) != len(columns) for row in actual_rows):
        return False
    return all(
        number_matches(expected, actual, tolerance)
        if field in numeric_columns
        else type(expected) is type(actual) and expected == actual
        for original, received in zip(expected_rows, actual_rows, strict=True)
        for field, expected, actual in zip(columns, original, received, strict=True)
    )


def _score_analysis(reference, actual):
    if not actual:
        return {"available": False}
    target = reference.values
    keys = ("baseline", "current", "delta", "growth_rate")
    group_fields = ("member", "baseline", "current", "delta", "contribution_rate")
    expected_groups = [list(map(group.get, group_fields)) for group in target["groups"]]
    actual_groups = [
        list(map(group.get, group_fields)) for group in actual.get("groups", [])
    ]
    reconciliation = target["reconciliation"]
    actual_reconciliation = actual.get("reconciliation")
    return {
        "request": actual.get("request") == reference.request.model_dump(mode="json"),
        "totals": all(
            key in actual
            and number_matches(target[key], actual[key], reference.tolerance)
            for key in keys
        ),
        "groups": rows_match(
            expected_groups,
            actual_groups,
            group_fields,
            group_fields[1:],
            reference.tolerance,
        )
        and actual.get("aligned_group_count") == target["aligned_group_count"],
        "contribution_status": actual.get("contribution_status")
        == target["contribution_status"],
        "reconciliation": (
            actual_reconciliation is None
            if reconciliation is None
            else isinstance(actual_reconciliation, dict)
            and actual_reconciliation.get("passed") is reconciliation["passed"]
            and all(
                key in actual_reconciliation
                and number_matches(
                    value, actual_reconciliation[key], reference.tolerance
                )
                for key, value in reconciliation.items()
                if key != "passed"
            )
        ),
    }


def score_turn(
    expected: ExpectedTurn,
    actual: Observation,
    *,
    read_artifact: ReadArtifact | None = None,
) -> dict[str, bool]:
    response, state = actual.response, actual.state
    records = response.tool_call_records
    task_steps = [
        [step["step_id"], step["tool_name"]] for step in state.get("task_plan", [])
    ]
    sql_results = sum(
        bool(result.get("executed_sql")) for result in response.results.values()
    )
    checks = {
        "intent": state.get("intent") == expected.intent,
        "route": response.route == expected.route,
        "status": response.status == expected.status,
        "error": (response.error.category if response.error else None)
        == expected.error,
        "tool_order": [record.tool_name for record in records] == expected.tools,
        "task_steps": task_steps == expected.task_steps,
        "business_sql": (
            state.get("sql_queries_used")
            == expected.business_sql_calls
            == sum(record.tool_name == "query_data" for record in records)
            == sql_results
        ),
    }
    for step, arguments in expected.arguments.items():
        matching = [record for record in records if record.step_id == step]
        checks[f"{step}.arguments"] = (
            len(matching) == 1 and matching[0].arguments == arguments
        )

    for query in expected.queries:
        result, ref = actual.result(query.step), query.reference
        plan = query.plan.model_dump(mode="json")
        checks[f"{query.step}.scope"] = all(
            result.get(field) == plan[field]
            for field in ("metric_id", "time_range", "dimensions", "filters")
        ) and result.get("default_filters") == {"order_status": "delivered"}
        query_records = [record for record in records if record.step_id == query.step]
        checks[f"{query.step}.parameters"] = len(query_records) == 1 and query_records[
            0
        ].arguments == {
            "metric_id": plan["metric_id"],
            "dimensions": plan["dimensions"],
            "filters": [
                {"field": item["field"], "operator": item["operator"]}
                for item in plan["filters"]
            ],
            "limit": plan["limit"],
        }
        checks[f"{query.step}.state"] = result.get("status") == query.status and bool(
            result.get("executed_sql")
        )
        checks[f"{query.step}.rows"] = (
            result.get("columns") == ref.columns
            and result.get("row_count") == len(ref.rows)
            and rows_match(
                ref.rows,
                result.get("rows"),
                ref.columns,
                ref.numeric_columns,
                ref.tolerance,
            )
        )
        if expected.route == "short":
            checks["effective_plan"] = state.get("query_plan") == {
                key: value
                for key, value in plan.items()
                if key != "clarification_question"
            }

    if expected.analysis:
        checks.update(
            {
                f"analysis.{name}": passed
                for name, passed in _score_analysis(
                    expected.analysis, actual.result(expected.analysis.step)
                ).items()
            }
        )
    checks.update(
        check_delivery(expected, actual, read_artifact, number_matches, rows_match)
    )
    return checks


def score_case(
    agent: Agent,
    planner: ScriptedPlanner,
    case: EvalCase,
    *,
    read_artifact: ReadArtifact | None = None,
) -> list[dict[str, bool]]:
    """Evaluate a reviewed dialogue using isolated sessions and frozen evidence."""
    prefix = uuid4().hex
    checks = []
    for turn in case.turns:
        planner.set_reply(turn.mock)
        actual = observe_turn(agent, f"{prefix}-{turn.session}", turn.question)
        checks.append(score_turn(turn.expected, actual, read_artifact=read_artifact))
    return checks
