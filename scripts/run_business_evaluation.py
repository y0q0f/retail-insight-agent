"""Freeze independently queried ODS evidence or run Phase 08-A local ChatBI cases."""

import argparse
import json
import re
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from retail_insight_agent.evaluation.business_dataset import Catalog, build_reference
from retail_insight_agent.evaluation.business_runner import (
    compare_results,
    run_business_cases,
    summarize,
)
from retail_insight_agent.evaluation.business_score import SCORER_VERSION
from retail_insight_agent.evaluation.reference import fingerprint

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "evals/business"
DATABASE = ROOT / "data/warehouse/retailinsight.duckdb"


def _encode(data) -> bytes:
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, default=str)
        + "\n"
    ).encode()


def _freeze(catalog, output):
    packed = _encode(build_reference(catalog, DATABASE))
    frozen = {
        "version": catalog.manifest["version"],
        "sha256": catalog.dataset_hashes(),
        "oracle_sha256": sha256(packed).hexdigest(),
    }
    lock_path = FOLDER / "sha256.json"
    if lock_path.exists() and lock_path.read_bytes() != _encode(frozen):
        raise ValueError(
            "Replay differs from the frozen corpus; use a new corpus version"
        )
    with output.open("xb") as stream:
        stream.write(packed)
    if not lock_path.exists():
        with lock_path.open("xb") as stream:
            stream.write(_encode(frozen))
    return frozen


def _load(catalog, source, cases):
    locked = json.loads((FOLDER / "sha256.json").read_text(encoding="utf-8"))
    if locked["sha256"] != catalog.dataset_hashes() or locked[
        "oracle_sha256"
    ] != fingerprint(source):
        raise ValueError("Corpus or reference hash differs from the frozen version")
    # The frozen oracle uses sorted pretty JSON. Read only the selected case records.
    keys = {case.case_id.encode("ascii") for case in cases}
    reference = {"queries": {}, "analyses": {}}
    section = None
    record = None
    with source.open("rb") as stream:
        for line in stream:
            if name := re.match(rb'^  "(queries|analyses)": \{$', line.rstrip()):
                section = name[1].decode("ascii")
            elif section and line.startswith(b"  }"):
                section = None
            elif section and (
                key := re.match(rb'^    "([A-Z]{3}-0[1-8]/[^"]+)": ', line)
            ):
                record = [line] if key[1].split(b"/")[0] in keys else None
            elif section and record is not None:
                record.append(line)
                if line.startswith(b"    }"):
                    reference[section].update(
                        json.loads(b"{" + b"".join(record).strip().rstrip(b",") + b"}")
                    )
                    record = None
    required_queries = sum(
        len(turn.queries) for case in cases for turn in case.expected
    )
    required_analyses = sum(
        turn.analysis is not None for case in cases for turn in case.expected
    )
    if (len(reference["queries"]), len(reference["analyses"])) != (
        required_queries,
        required_analyses,
    ):
        raise ValueError("Reference records do not match the selected cases")
    return locked, reference


def _line(stream, row):
    stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    stream.flush()


def source_fingerprint(sources: Path) -> str:
    code = sha256()
    for path in sorted(sources.rglob("*.py")):
        code.update(str(path.relative_to(sources)).encode())
        code.update(bytes.fromhex(fingerprint(path)))
    return code.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("freeze", "smoke", "quick", "dev"))
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case-id")
    parser.add_argument(
        "--against", type=Path, help="Compare selected cases with a previous local run"
    )
    args = parser.parse_args()
    catalog = Catalog(FOLDER, development_only=args.stage != "freeze")
    core = ROOT / "evals/datasets/agent_cases.jsonl"
    if fingerprint(core) != catalog.manifest["core_sha256"]:
        raise ValueError("Frozen Phase 07 data changed")
    if args.stage == "freeze":
        print(_encode(_freeze(catalog, args.reference)).decode(), end="")
        return 0
    if args.output is None:
        parser.error("Run stages require a new --output directory")

    cases = catalog.select(args.stage, case_id=args.case_id)
    locked, reference = _load(catalog, args.reference, cases)
    prior_scores = None
    if args.against:
        scores = args.against / "scores.jsonl"
        prior = json.loads((args.against / "summary.json").read_text(encoding="utf-8"))
        if (
            prior["mode"] != "local_rules"
            or prior["oracle_sha256"] != locked["oracle_sha256"]
            or prior["scores_sha256"] != fingerprint(scores)
        ):
            raise ValueError("Baseline mode, reference or score hash differs")
        prior_scores = [
            json.loads(line) for line in scores.read_text(encoding="utf-8").splitlines()
        ]
        if not {case.case_id for case in cases} <= {
            case["case_id"] for case in prior_scores
        }:
            raise ValueError("Comparison baseline omits selected cases")
    args.output.mkdir(parents=True)
    recorded = []

    with (
        (args.output / "trace.jsonl").open("x", encoding="utf-8") as trace,
        (args.output / "scores.jsonl").open("x", encoding="utf-8") as scores,
    ):

        def record_case(case):
            _line(scores, case)
            recorded.append(case)

        run_business_cases(
            catalog, cases, reference, ROOT, lambda row: _line(trace, row), record_case
        )
    report = {
        "scorer_version": SCORER_VERSION,
        "source_sha256": source_fingerprint(ROOT / "src/retail_insight_agent"),
        "version": locked["version"],
        "oracle_sha256": locked["oracle_sha256"],
        "started_with_stage": args.stage,
        "cases_selected": len(cases),
        "mode": "local_rules",
        "finished_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "summary": summarize(recorded),
        "trace_sha256": fingerprint(args.output / "trace.jsonl"),
        "scores_sha256": fingerprint(args.output / "scores.jsonl"),
    }
    if prior_scores is not None:
        report["comparison"] = compare_results(prior_scores, recorded)
    (args.output / "summary.json").write_bytes(_encode(report))
    print(_encode(report).decode(), end="")
    return int(any(case["verdict"] == "failed" for case in recorded))


if __name__ == "__main__":
    raise SystemExit(main())
