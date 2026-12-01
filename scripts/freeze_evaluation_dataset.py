"""Freeze or verify Phase 07 reference data without invoking the Agent."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from audit_evaluation_reference import REVIEW, ROOT, audit, read_yaml

from retail_insight_agent.evaluation.dataset import (
    CORE_DISTRIBUTION,
    DATA_VERSION,
    EvalCase,
    load_cases,
)

VERSION = "retailinsight-core-v1.0.0"
DATASET = ROOT / "evals/datasets/agent_cases.jsonl"
MANIFEST = DATASET.with_suffix(".manifest.json")
SOURCES = ("questions", "expectations", "reference_sql", "mock_replies")
SPLITS = {"dev": 20, "holdout": 10}


def _date_range(reviewed_dates):
    return dict(zip(("start", "end"), reviewed_dates, strict=True))


def _expected_turn(spec, prefix, periods, reference):
    result = {
        "intent": spec["intent"],
        "context_mode": spec.get(
            "context_mode", "follow_up" if "inheritance" in spec else "new"
        ),
        "route": spec["route"],
        "status": spec["status"],
        "error": spec.get("error"),
        "tools": ["retrieve_knowledge"] if spec["route"] == "short" else [],
        "task_steps": [],
        "arguments": {},
        "queries": [],
    }
    if "rejected_dimension" in spec:
        result["rejected_dimension"] = spec["rejected_dimension"]
    for step, metric, period, dims, filters, limit in spec.get("queries", []):
        result["queries"].append(
            {
                "step": step,
                "plan": {
                    "metric_id": metric,
                    "time_range": _date_range(periods[period]),
                    "dimensions": dims,
                    "filters": [
                        {
                            "field": field,
                            "operator": "in" if isinstance(value, list) else "eq",
                            "value": value,
                        }
                        for field, value in filters.items()
                    ],
                    "order_by": [{"field": metric, "direction": "desc"}]
                    if limit is not None
                    else [],
                    "limit": limit,
                },
                "reference": reference["queries"][f"{prefix}/{step}"],
            }
        )
        result["tools"].append("query_data")
        if spec["route"] == "multi":
            result["task_steps"].append([step, "query_data"])
    result["business_sql_calls"] = spec.get(
        "business_sql_calls", len(result["queries"])
    )

    if analysis := spec.get("analysis"):
        plans = {q["step"]: q["plan"] for q in result["queries"]}
        baseline, current = plans["baseline_total"], plans["current_total"]
        metric = baseline["metric_id"]
        result["analysis"] = {
            "request": {
                "metric_id": metric,
                "baseline_time_range": baseline["time_range"],
                "current_time_range": current["time_range"],
                "filters": baseline["filters"],
                "dimension": analysis.get("dimension"),
                "top_n": analysis.get("top_n"),
            },
            "values": reference["analyses"][prefix],
            "tolerance": "0.000001" if metric == "item_sales_aov" else "0.000000000001",
        }
        result["tools"].append("analyze_metric_change")
        result["task_steps"].append(["analysis", "analyze_metric_change"])
        result["arguments"]["analysis"] = {
            "metric_id": metric,
            "dimension": analysis.get("dimension"),
            "query_refs": {role: role for role in plans},
        }

    if delivery := spec.get("delivery"):
        kind, x_field, y_field = delivery["chart"]
        chart = {"kind": kind, "x_field": x_field, "y_field": y_field}
        result["chart"] = {"step": "chart", **chart}
        result["reports"] = [
            {"step": fmt, "format": fmt} for fmt in delivery["reports"]
        ]
        result["tools"].extend(
            ["create_chart", *(["export_report"] * len(result["reports"]))]
        )
        result["task_steps"].append(["chart", "create_chart"])
        result["arguments"]["chart"] = {"source_step_id": "analysis", **chart}
        for report in result["reports"]:
            step = report["step"]
            result["task_steps"].append([step, "export_report"])
            result["arguments"][step] = {
                "source_step_id": "analysis",
                "format": report["format"],
            }
    return result


def _make_cases(reference, sources):
    questions, expectations, _, mock = sources
    expected_cases = expectations["cases"]
    if questions.keys() != expected_cases.keys() or questions.keys() != mock.keys():
        raise ValueError("Question, expectation and Mock case IDs differ")
    for case_id, case in questions.items():
        turns = []
        pairs = zip(case["turns"], expected_cases[case_id], mock[case_id], strict=True)
        for turn_no, (question, spec, reply) in enumerate(pairs, 1):
            prefix = f"{case_id}/{turn_no}"
            turn = {
                **question,
                "expected": _expected_turn(
                    spec, prefix, expectations["periods"], reference
                ),
                "mock": reply,
            }
            if "inheritance" in spec:
                turn["inheritance"] = spec["inheritance"]
            turns.append(turn)
        yield {**case, "case_id": case_id, "data_version": DATA_VERSION, "turns": turns}


def _verify_records(records, reference):
    if (
        len({case.case_id for case in records}) != len(records)
        or Counter(case.split for case in records) != SPLITS
        or Counter(case.category for case in records) != CORE_DISTRIBUTION
        or sum(case.smoke for case in records) != 5
    ):
        raise ValueError("Core dataset does not match the reviewed distribution")

    queries, analyses = {}, {}
    for case in records:
        for turn_no, turn in enumerate(case.turns, 1):
            prefix = f"{case.case_id}/{turn_no}"
            for query in turn.expected.queries:
                key = f"{prefix}/{query.step}"
                if key in queries:
                    raise ValueError(f"Duplicate query reference: {key}")
                queries[key] = query.reference.model_dump(mode="json")
            if analysis := turn.expected.analysis:
                analyses[prefix] = analysis.values

    if queries != reference["queries"]:
        raise ValueError(
            "Frozen query evidence differs from freshly replayed ODS results"
        )
    if analyses != json.loads(json.dumps(reference["analyses"], default=str)):
        raise ValueError(
            "Frozen analysis evidence differs from independent calculations"
        )
    expected_turns = [turn.expected for case in records for turn in case.turns]
    if (
        len(expected_turns) != reference["turns"]
        or sum(not turn.business_sql_calls for turn in expected_turns)
        != reference["zero_sql_turns"]
    ):
        raise ValueError("Frozen turn counts differ from the reference audit")


def _atomic_write(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_bytes(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def generate(database, *, check):
    if not __debug__:
        raise RuntimeError("Dataset build requires enabled reference audit assertions")
    source_hashes = {
        name: sha256((REVIEW / f"{name}.yaml").read_bytes()).hexdigest()
        for name in SOURCES
    }
    reference = audit(database)
    sources = [read_yaml(name) for name in SOURCES]
    records = list(_make_cases(reference, sources))
    # Explicit UTF-8 JSON Lines. Decimal values retain their decimal representation.
    lines = [
        json.dumps(record, ensure_ascii=False, separators=(",", ":"), default=str)
        for record in records
    ]
    encoded = ("\n".join(lines) + "\n").encode("utf-8")
    validated = [EvalCase.model_validate_json(line) for line in lines]
    _verify_records(validated, reference)
    splits_by_category = {
        split: dict(
            sorted(
                Counter(
                    case.category for case in validated if case.split == split
                ).items()
            )
        )
        for split in SPLITS
    }
    manifest = {
        "dataset_version": VERSION,
        "dataset_file": DATASET.name,
        "dataset_sha256": sha256(encoded).hexdigest(),
        "data_version": DATA_VERSION,
        "database_sha256": reference["database_sha256"],
        "case_count": len(records),
        "split_counts": SPLITS,
        "split_categories": splits_by_category,
        "smoke_case_ids": [case.case_id for case in validated if case.smoke],
        "turn_count": reference["turns"],
        "zero_sql_turn_count": reference["zero_sql_turns"],
        "query_count": reference["query_count"],
        "reference_row_count": reference["reference_rows"],
        "analysis_count": len(reference["analyses"]),
        "review_source_sha256": {
            f"{name}.yaml": digest for name, digest in source_hashes.items()
        },
    }
    metadata = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )
    for path, content in ((DATASET, encoded), (MANIFEST, metadata)):
        if path.exists() and path.read_bytes() != content:
            raise ValueError(f"{path.name} differs from replay for {VERSION}")
        if check and not path.is_file():
            raise FileNotFoundError(path)
    if not check:
        for path, content in ((DATASET, encoded), (MANIFEST, metadata)):
            if not path.is_file():
                _atomic_write(path, content)
    for stage, count in (("smoke", 5), ("quick", 20), ("core", 30)):
        selected = load_cases(DATASET, stage)
        if len(selected) != count or (
            stage != "core" and any(case.split != "dev" for case in selected)
        ):
            raise ValueError(f"Unexpected selection for {stage}")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", type=Path, default=ROOT / "data/warehouse/retailinsight.duckdb"
    )
    parser.add_argument(
        "--check", action="store_true", help="Verify the frozen files without writing"
    )
    args = parser.parse_args()
    print(
        json.dumps(
            generate(args.database, check=args.check), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
