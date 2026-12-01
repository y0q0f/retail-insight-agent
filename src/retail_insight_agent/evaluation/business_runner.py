"""Submit plain conversation turns through the same FastAPI contract as ChatBI."""

from collections import Counter
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from secrets import token_bytes
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from fastapi.testclient import TestClient
from httpx import HTTPError

from ..agent import AgentLimits, open_agent
from ..api.application import create_app
from ..api.local_planner import LocalChatPlanner, resolve_sales_year
from ..delivery.artifacts import ArtifactStore
from ..delivery.charts import create_chart
from ..query import QueryTools
from ..query.views import install_query_view
from ..semantic.retriever import Retriever
from .business_score import diagnose, score
from .business_trace import TracedAgent, TracedPlanner
from .reference import fingerprint


def _wait(client, session, request_id, headers):
    path = f"/sessions/{session}/requests/{request_id}"
    deadline = monotonic() + 20
    while monotonic() < deadline:
        result = client.get(path, headers=headers).raise_for_status().json()
        if result["status"] != "running":
            return result
        sleep(0.02)
    raise TimeoutError("API turn did not finish in time")


def _read_artifact(client, session, headers, artifact):
    mime = {
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pdf": "application/pdf",
    }[artifact["format"]]
    result = client.get(
        f"/artifacts/{artifact['artifact_id']}",
        params={"session_id": session},
        headers=headers,
    )
    return (
        result.content
        if result.status_code == 200 and result.headers.get("content-type") == mime
        else None
    )


def _execute(
    client,
    agent,
    catalog,
    case,
    reference,
    record_trace,
    *,
    mode="local_rules",
    begin_turn=None,
):
    sessions = {}
    turns = []
    for index, (user, expected) in enumerate(
        zip(case.inputs, case.expected, strict=True), 1
    ):
        if begin_turn:
            begin_turn(case.case_id, index)
        key = f"{case.case_id}/{index}"
        if expected.behavior == "blocked":
            # Still submit the user utterance. Blocked capabilities have no pass denominator.
            verdict = {"turn": index, "verdict": "blocked", "reason": expected.reason}
        else:
            verdict = {
                "turn": index,
                "expected_behavior": expected.behavior,
                "expected_route": expected.route,
                "reference_key": key,
            }
        if user.session not in sessions:
            session = client.post("/sessions").raise_for_status().json()
            sessions[user.session] = (
                session["session_id"],
                {"X-Session-Token": session["session_token"]},
            )
        session_id, headers = sessions[user.session]
        agent.last = None
        try:
            submitted = client.post(
                "/chat",
                json={"session_id": session_id, "message": user.message},
                headers=headers,
            )
            reply = _wait(
                client,
                session_id,
                submitted.raise_for_status().json()["request_id"],
                headers,
            )
            if agent.last is None:
                raise RuntimeError(
                    "Agent observation missing for completed API request"
                )
            observation, events, _ = agent.last
            trace = agent.trace(reply)
            record_trace(
                {"case_id": case.case_id, "turn": index, "mode": mode, **trace}
            )
            if expected.behavior != "blocked":
                checks = score(
                    catalog,
                    expected,
                    reference,
                    key,
                    observation,
                    events,
                    reply,
                    partial(_read_artifact, client, session_id, headers),
                )
                stage = diagnose(checks)
                verdict.update(
                    verdict="failed" if stage else "passed",
                    first_failure=stage,
                    checks=checks,
                    actual_error=(reply.get("error") or {}).get("code"),
                )
        except (HTTPError, RuntimeError, TimeoutError) as error:
            record_trace(
                {
                    "case_id": case.case_id,
                    "turn": index,
                    "mode": mode,
                    "infrastructure_error": type(error).__name__,
                }
            )
            verdict.update(
                verdict="failed",
                first_failure="infrastructure",
                actual_error=type(error).__name__,
            )
        turns.append(verdict)
        if getattr(agent.planner.delegate, "stop_reason", None):
            break
    outcomes = {turn["verdict"] for turn in turns}
    verdict = (
        "failed"
        if "failed" in outcomes
        else "blocked"
        if "blocked" in outcomes
        else "passed"
    )
    return {
        "case_id": case.case_id,
        "category": case.category,
        "split": case.split,
        "verdict": verdict,
        "turns": turns,
    }


@contextmanager
def _runtime(tools, retriever, case_dir, salt, *, delegate=None, pilot_limits=None):
    artifacts = ArtifactStore(case_dir)
    planner = TracedPlanner(
        delegate or LocalChatPlanner(tools.metrics, tools.limits.max_rows)
    )
    with open_agent(
        tools,
        retriever,
        planner,
        checkpoint_path=case_dir / "checkpoints.sqlite",
        limits=(
            (pilot_limits or AgentLimits(max_steps=6, max_tool_calls=6, max_repairs=0))
            if delegate
            else AgentLimits(max_steps=8)
        ),
        artifact_store=artifacts,
    ) as agent:
        yield TracedAgent(agent, planner, salt=salt), artifacts, create_chart


def run_business_cases(
    catalog,
    cases,
    reference,
    root: Path,
    record_trace,
    record_case,
    *,
    planner_factory=None,
    begin_turn=None,
    pilot_limits=None,
):
    source = root / "data/warehouse/retailinsight.duckdb"
    snapshot = catalog.manifest["warehouse_sha256"]
    salt = token_bytes(32)
    with TemporaryDirectory(prefix="retail-business-eval-") as out:
        temporary = Path(out)
        database = temporary / "runtime.duckdb"
        copyfile(source, database)
        if fingerprint(database) != snapshot:
            raise ValueError("Warehouse SHA-256 differs")
        install_query_view(database)
        tools = QueryTools(database, root)
        retriever = Retriever(root / "data/vector")
        delegate = planner_factory(tools) if planner_factory else None
        mode = "real_e2e" if delegate else "local_rules"
        for case in cases:
            case_dir = temporary / case.case_id
            case_dir.mkdir()
            runtime = partial(
                _runtime,
                tools,
                retriever,
                case_dir,
                salt,
                delegate=delegate,
                pilot_limits=pilot_limits,
            )
            with TestClient(
                create_app(runtime, resolve_follow_up=resolve_sales_year)
            ) as client:
                agent = client.app.state.sessions.agent
                record_case(
                    _execute(
                        client,
                        agent,
                        catalog,
                        case,
                        reference,
                        record_trace,
                        mode=mode,
                        begin_turn=begin_turn,
                    )
                )
            if getattr(delegate, "stop_reason", None):
                break


def summarize(cases):
    by_category = {}
    by_phase = Counter()
    for case in cases:
        by_category.setdefault(case["category"], Counter())[case["verdict"]] += 1
        for turn in case["turns"]:
            if turn.get("first_failure"):
                by_phase[turn["first_failure"]] += 1
    return {
        "cases": dict(Counter(case["verdict"] for case in cases)),
        "turns": dict(
            Counter(turn["verdict"] for case in cases for turn in case["turns"])
        ),
        "categories": by_category,
        "first_failed_phase_by_turn": by_phase,
    }


def compare_results(before, after):
    by_id = {case["case_id"]: case for case in before}
    differences = []
    unchanged = 0
    for case in after:
        previous = by_id.get(case["case_id"])
        if previous is None:
            raise ValueError(f"No baseline for {case['case_id']}")
        old = [turn.get("first_failure") for turn in previous["turns"]]
        new = [turn.get("first_failure") for turn in case["turns"]]
        if previous["verdict"] == case["verdict"] and old == new:
            unchanged += 1
            continue
        differences.append(
            {
                "case_id": case["case_id"],
                "before": previous["verdict"],
                "after": case["verdict"],
                "first_failures_before": old,
                "first_failures_after": new,
            }
        )
    return {"compared": len(after), "unchanged": unchanged, "differences": differences}
