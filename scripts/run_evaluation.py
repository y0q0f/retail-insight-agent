"""Replay frozen cases against the local Agent without provider calls."""

import argparse
import json
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import uuid4
from zoneinfo import ZoneInfo

import duckdb

from retail_insight_agent.agent import AgentLimits, open_agent
from retail_insight_agent.delivery.artifacts import ArtifactStore
from retail_insight_agent.evaluation.dataset import load_cases
from retail_insight_agent.evaluation.mock import MODEL_ID, ScriptedPlanner
from retail_insight_agent.evaluation.reference import fingerprint
from retail_insight_agent.evaluation.scoring import observe_turn, score_turn
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view
from retail_insight_agent.semantic.retriever import Retriever

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals/datasets/agent_cases.jsonl"
DATABASE = ROOT / "data/warehouse/retailinsight.duckdb"
INDEX = ROOT / "data/vector"
COUNTS = {"smoke": 5, "quick": 20, "core": 30}


def run_case(agent, planner, artifacts, case):
    turns = []
    prefix = uuid4().hex
    for index, turn in enumerate(case.turns, 1):
        planner.set_reply(turn.mock)
        observed = observe_turn(agent, f"{prefix}-{turn.session}", turn.question)
        expected = turn.expected
        checks = score_turn(expected, observed, read_artifact=artifacts.read)
        failures = [key for key, passed in checks.items() if not passed]
        parameters = [
            checks[f"{query.step}.scope"]
            and checks[f"{query.step}.parameters"]
            and (expected.route != "short" or checks["effective_plan"])
            for query in expected.queries
        ]
        parameters.extend(
            checks[f"{step}.arguments"]
            and (
                expected.analysis is None
                or step != expected.analysis.step
                or checks.get("analysis.request", False)
            )
            for step in expected.arguments
        )
        multi_turn = (
            case.category == "multi_turn" and expected.context_mode == "follow_up"
        )
        follow_up_ok = (
            checks["route"]
            and checks["status"]
            and checks["error"]
            and checks["business_sql"]
            and (not expected.queries or checks.get("effective_plan", False))
        )
        turns.append(
            {
                "turn": index,
                "session_alias": turn.session,
                "expected": expected.model_dump(mode="json"),
                "actual": observed.response.model_dump(
                    mode="json", exclude={"session_id"}
                ),
                "plan_state": {
                    key: observed.state.get(key)
                    for key in ("intent", "query_plan", "task_plan", "sql_queries_used")
                },
                "checks": checks,
                "failures": failures,
                "metrics": {
                    "route": [checks["route"]],
                    "tool_selection": [checks["tool_order"]],
                    "parameters": parameters,
                    "sql_results": [
                        checks[f"{query.step}.state"] and checks[f"{query.step}.rows"]
                        for query in expected.queries
                    ],
                    "follow_up": [follow_up_ok] if multi_turn else [],
                    "reconciliation": (
                        [checks.get("analysis.reconciliation", False)]
                        if expected.analysis
                        and expected.analysis.values["reconciliation"] is not None
                        else []
                    ),
                },
            }
        )
    return {
        "case_id": case.case_id,
        "split": case.split,
        "category": case.category,
        "passed": all(not turn["failures"] for turn in turns),
        "turns": turns,
    }


def summarize(cases):
    turns = [turn for case in cases for turn in case["turns"]]
    metrics = (
        {
            key: [passed for turn in turns for passed in turn["metrics"][key]]
            for key in turns[0]["metrics"]
        }
        if turns
        else {}
    )
    metrics["end_to_end"] = [case["passed"] for case in cases]
    return {
        key: {"passed": sum(values), "applicable": len(values)}
        for key, values in metrics.items()
    }


def run(stage, output):
    manifest = json.loads(
        DATASET.with_suffix(".manifest.json").read_text(encoding="utf-8")
    )
    if fingerprint(DATASET) != manifest["dataset_sha256"]:
        raise ValueError("Frozen dataset SHA-256 differs")
    cases = load_cases(DATASET, stage)
    if len(cases) != COUNTS[stage] or (
        stage != "core" and any(case.split != "dev" for case in cases)
    ):
        raise ValueError("Unexpected stage selection")
    if fingerprint(DATABASE) != manifest["database_sha256"] or any(
        query.reference.database_sha256 != manifest["database_sha256"]
        for case in cases
        for turn in case.turns
        for query in turn.expected.queries
    ):
        raise ValueError("Warehouse or reference SHA-256 differs")
    started = datetime.now(ZoneInfo("Asia/Shanghai"))
    with TemporaryDirectory(prefix="retail-agent-eval-") as directory:
        temporary = Path(directory)
        database = temporary / "runtime.duckdb"
        copyfile(DATABASE, database)
        if fingerprint(database) != manifest["database_sha256"]:
            raise ValueError("Warehouse changed while copying")
        # Phase 06 runtime uses the existing local index in keyword-only mode.
        with closing(duckdb.connect(str(database), read_only=True)) as connection:
            has_view = connection.execute(
                "SELECT count(*) FROM duckdb_views() WHERE schema_name = ? AND view_name = ?",
                ("ads", "ads_query_order_items"),
            ).fetchone()[0]
        if not has_view:
            install_query_view(database)
        planner = ScriptedPlanner()
        artifacts = ArtifactStore(temporary)
        cases_run = []
        with (
            output.open("x", encoding="utf-8") as evidence,
            open_agent(
                QueryTools(database, ROOT),
                Retriever(INDEX),
                planner,
                checkpoint_path=temporary / "sessions.sqlite",
                limits=AgentLimits(max_steps=8),
                artifact_store=artifacts,
            ) as agent,
        ):
            for case in cases:
                record = run_case(agent, planner, artifacts, case)
                evidence.write(json.dumps(record, ensure_ascii=False) + "\n")
                evidence.flush()
                cases_run.append(record)
    if (
        fingerprint(DATASET) != manifest["dataset_sha256"]
        or fingerprint(DATABASE) != manifest["database_sha256"]
    ):
        raise ValueError("Frozen inputs changed during evaluation")
    counts = {
        split: summarize([case for case in cases_run if case["split"] == split])
        for split in ("dev", "holdout")
        if any(case["split"] == split for case in cases_run)
    }
    return {
        "stage": stage,
        "started_at": started.isoformat(),
        "mode": "mock_offline",
        "planner": MODEL_ID,
        "retrieval": "BM25",
        "dataset_version": manifest["dataset_version"],
        "dataset_sha256": manifest["dataset_sha256"],
        "database_sha256": manifest["database_sha256"],
        "evidence_sha256": sha256(output.read_bytes()).hexdigest(),
        "overall": summarize(cases_run),
        "splits": counts,
        "failures": [
            {
                "case_id": case["case_id"],
                "turns": [
                    {
                        "turn": turn["turn"],
                        "checks": turn["failures"],
                        "agent_error": turn["actual"]["error"],
                    }
                    for turn in case["turns"]
                    if turn["failures"]
                ],
            }
            for case in cases_run
            if not case["passed"]
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=COUNTS)
    parser.add_argument(
        "--output", type=Path, required=True, help="New local JSONL evidence file"
    )
    args = parser.parse_args()
    if args.output.exists() or args.output.with_suffix(".summary.json").exists():
        parser.error("Use a new output path to preserve prior evidence")
    summary = run(args.stage, args.output)
    rendered = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    args.output.with_suffix(".summary.json").write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return int(bool(summary["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
