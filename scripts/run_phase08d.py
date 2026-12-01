"""Run the authorized frozen Phase 08-D Pilot in two isolated, serial modes."""

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from run_business_evaluation import FOLDER, ROOT, _line, _load, source_fingerprint
from run_llm_pilot import PILOT, SMOKE, _planning

from retail_insight_agent.agent.models import AgentLimits
from retail_insight_agent.api.planner_settings import ProviderSettings
from retail_insight_agent.evaluation.business_dataset import Catalog
from retail_insight_agent.evaluation.business_runner import run_business_cases
from retail_insight_agent.evaluation.business_score import _expected_intents
from retail_insight_agent.evaluation.pilot_ledger import PilotLedger
from retail_insight_agent.evaluation.provider_pilot import (
    PROMPT_VERSION,
    Budget,
    ProviderPlanner,
)
from retail_insight_agent.evaluation.reference import fingerprint
from retail_insight_agent.query.models import ErrorCategory, QueryIssue

MODEL = "qwen3.7-flash"
HOST = "maas.qianwenaiapi.com"
URL = f"https://{HOST}/compatible-mode/v1"
RATES = {
    "input": Decimal("0.20"),
    "cached_input": Decimal("0.04"),
    "output": Decimal("0.80"),
}
LIMITS = AgentLimits(max_steps=8, max_tool_calls=8, max_repairs=0)
LIMIT_REQUESTS, LIMIT_TOKENS, LIMIT_USD = 80, 300_000, Decimal("2.00")
# Upper USD tariffs allow for FX differences and ignore any cache discount.
RESERVE_INPUT, RESERVE_OUTPUT = Decimal("0.20"), Decimal("0.80")
DATA = ROOT / "data"


def _now():
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()


class RequestJournal:
    def __init__(self, stream, call, *, secret, fx):
        self.stream = stream
        self.call = call
        self.secret = secret
        self.fx = fx
        self.mode = None
        self.turn = None
        self.calls = 0

    def begin_turn(self, identifier, turn):
        self.turn = (identifier, turn)

    def redact(self, value):
        if isinstance(value, str):
            return value.replace(self.secret, "[redacted]") if self.secret else value
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, dict):
            return {self.redact(k): self.redact(v) for k, v in value.items()}
        return value

    def persist(self, row):
        _line(self.stream, self.redact(row))
        os.fsync(self.stream.fileno())

    def __call__(self, **kwargs):
        if self.mode is None or self.turn is None or kwargs["model"] != MODEL:
            raise QueryIssue(
                ErrorCategory.CONFIGURATION_ERROR, "Pilot request scope is invalid."
            )
        kwargs.pop("max_tokens")
        kwargs.update(max_completion_tokens=1190, extra_body={"enable_thinking": False})
        decision = json.loads(kwargs["messages"][1]["content"])["schema"]["title"]
        case_id, turn = self.turn
        self.calls += 1
        event = {
            "attempt": self.calls,
            "mode": self.mode,
            "case_id": case_id,
            "turn": turn,
            "decision": decision,
            "model_requested": MODEL,
            "started_at": _now(),
        }
        self.persist(event | {"event": "started"})
        try:
            reply = self.call(**kwargs)
        except Exception as error:
            self.persist(
                event
                | {
                    "event": "finished",
                    "ended_at": _now(),
                    "transport_error": type(error).__name__,
                    "http_status": getattr(error, "status_code", None),
                }
            )
            raise
        usage = reply.usage
        row = event | {
            "event": "finished",
            "ended_at": _now(),
            "model": reply.model,
            "provider_request_id": getattr(reply, "_request_id", None),
            "response_id": reply.id,
            "finish_reason": reply.choices[0].finish_reason if reply.choices else None,
            "raw_response": self.redact(reply.choices[0].message.content)[:24000]
            if reply.choices and isinstance(reply.choices[0].message.content, str)
            else None,
        }
        if usage:
            input_tokens, output_tokens = usage.prompt_tokens, usage.completion_tokens
            cached = getattr(
                getattr(usage, "prompt_tokens_details", None), "cached_tokens", None
            )
            row["usage"] = {
                "input": input_tokens,
                "output": output_tokens,
                "cached_input": cached,
                "total": usage.total_tokens,
            }
            if type(input_tokens) is int and type(output_tokens) is int:
                hit = (
                    cached if type(cached) is int and 0 <= cached <= input_tokens else 0
                )
                cny = (
                    RATES["input"] * (input_tokens - hit)
                    + RATES["cached_input"] * hit
                    + RATES["output"] * output_tokens
                ) / 1_000_000
                row.update(estimated_cny=str(cny), estimated_usd=str(cny / self.fx))
        self.persist(row)
        if reply.model != MODEL and not reply.model.startswith(f"{MODEL}-"):
            raise QueryIssue(
                ErrorCategory.CONFIGURATION_ERROR,
                "Provider returned an unexpected model.",
            )
        return reply


def _cases():
    catalog = Catalog(FOLDER, development_only=True)
    cases = [catalog.select("dev", case_id=k)[0] for k in PILOT]
    if len(cases) != 18 or sum(len(case.inputs) for case in cases) != 22:
        raise ValueError("Frozen Pilot size differs")
    frozen, reference = _load(catalog, DATA / "logs/phase08a/reference.json", cases)
    warehouse = fingerprint(DATA / "warehouse/retailinsight.duckdb")
    if warehouse != catalog.manifest["warehouse_sha256"]:
        raise ValueError("Pilot warehouse hash differs")
    if (
        fingerprint(ROOT / "evals/datasets/agent_cases.jsonl")
        != catalog.manifest["core_sha256"]
    ):
        raise ValueError("Frozen Phase 07 data changed")
    return catalog, cases, frozen, reference, warehouse


def _read(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _mode_scores(output, mode, cases, stop_reason):
    scores_file = output / f"{mode}-scores.raw.jsonl"
    trace_file = output / f"{mode}-trace.jsonl"
    traces = {(row["case_id"], row["turn"]): row for row in _read(trace_file)}
    scores = {}
    for row in _read(scores_file):
        if mode == "planning":
            scores[row["case_id"], row["turn"]] = row
        else:
            for turn in row["turns"]:
                scores[row["case_id"], turn["turn"]] = turn
    raw_intents = {}
    for row in _read(output / "provider_usage.jsonl"):
        if (
            row["mode"] == mode
            and row["event"] == "finished"
            and row["decision"] == "Intent"
        ):
            try:
                proposal = json.loads(row.get("raw_response"))
            except (ValueError, TypeError):
                proposal = None
            if isinstance(proposal, dict):
                raw_intents[row["case_id"], row["turn"]] = proposal.get("task_type")
    result = []
    for c in cases:
        for turn, expected in enumerate(c.expected, 1):
            key = c.case_id, turn
            trace, raw = traces.get(key), scores.get(key)
            error = (trace or {}).get("error") or (raw or {}).get("actual_error")
            original = raw_intents.get(key)
            original_intent_correct = (
                original in _expected_intents(expected) if original else None
            )
            final_ok = None
            if raw is None:
                verdict, layer = "not-run", "not-run"
                reason = stop_reason or "not_reached"
            elif error in {
                "quota_error",
                "authentication_error",
                "configuration_error",
                "timeout",
            } or (error == "resource_limit" and stop_reason == "resource_limit"):
                verdict, layer = "blocked", "blocked"
                reason = f"infrastructure_or_budget:{error}"
            else:
                passed = (
                    raw["passed"] if mode == "planning" else raw["verdict"] == "passed"
                )
                verdict = "passed" if passed else "failed"
                checks = raw["checks"]
                reason = (
                    raw.get("first_failure")
                    or error
                    or next((k for k, v in checks.items() if not v), None)
                    if not passed
                    else None
                )
                if mode == "planning":
                    final_checks = [
                        value for name, value in checks.items() if name != "intent"
                    ]
                    if passed and original_intent_correct:
                        layer = "A"
                    elif (
                        expected.route == "clarify"
                        and final_checks
                        and all(final_checks)
                    ):
                        layer = "B"
                    elif error or (trace or {}).get("route") == "clarify":
                        layer = "C"
                    else:
                        layer = "D"
                else:
                    final_checks = [v for name, v in checks.items() if name != "intent"]
                    final_ok = bool(final_checks) and all(
                        all(v.values()) for v in final_checks
                    )
                    if final_ok:
                        layer = "A" if passed and original_intent_correct else "B"
                    elif (
                        error
                        or (trace or {}).get("api_status") == "needs_clarification"
                    ) and not (trace or {}).get("sql_calls"):
                        layer = "C"
                    else:
                        layer = "D"
            result.append(
                {
                    "mode": mode,
                    "case_id": c.case_id,
                    "turn": turn,
                    "known_smoke": c.case_id in SMOKE,
                    "frozen_verdict": verdict,
                    "layer": layer,
                    "reason": reason,
                    "expected_sql_calls": len(expected.queries),
                    "original_intent": original,
                    "original_intent_correct": original_intent_correct,
                    "original_planning_and_checks_correct": verdict == "passed"
                    and original_intent_correct is True
                    if verdict in {"passed", "failed"}
                    else None,
                    "final_user_success": final_ok,
                    "raw_score": raw,
                }
            )
    return result


def _run_mode(output, mode, catalog, cases, reference, journal, ledger, *, request_cap):
    budget = Budget(
        request_cap,
        LIMIT_USD,
        RESERVE_INPUT,
        RESERVE_OUTPUT,
        ledger,
        reconcile_verified=True,
        mode_token_cap=LIMIT_TOKENS // 2,
    )
    journal.mode = mode
    planner = None

    def factory(tools):
        nonlocal planner
        planner = ProviderPlanner(journal, MODEL, tools.metrics, budget)
        return planner

    with (
        (output / f"{mode}-trace.jsonl").open("x", encoding="utf-8") as trace,
        (output / f"{mode}-scores.raw.jsonl").open("x", encoding="utf-8") as scores,
    ):
        if mode == "planning":
            _planning(
                catalog,
                cases,
                factory,
                trace,
                scores,
                begin_turn=journal.begin_turn,
                limits=LIMITS,
            )
        else:
            run_business_cases(
                catalog,
                cases,
                reference,
                ROOT,
                lambda row: _line(trace, journal.redact(row)),
                lambda row: _line(scores, row),
                planner_factory=factory,
                begin_turn=journal.begin_turn,
                pilot_limits=LIMITS,
            )
    return planner.stop_reason if planner else None, budget.mode_limit_reached


def run(output, call, *, secret, fx, offline_fixture=False):
    catalog, cases, frozen, reference, warehouse = _cases()
    output.mkdir(mode=0o700, parents=True)
    manifest = {
        "model": MODEL,
        "offline_fixture": offline_fixture,
        "base_url": URL,
        "started_at": _now(),
        "prompt_version": PROMPT_VERSION,
        "source_sha256": source_fingerprint(ROOT / "src/retail_insight_agent"),
        "runner_sha256": fingerprint(Path(__file__)),
        "warehouse_sha256": warehouse,
        "reference_sha256": frozen["oracle_sha256"],
        "dataset_sha256": frozen["sha256"],
        "cases": list(PILOT),
        "turns_per_mode": 22,
        "temperature": 0,
        "top_p": "provider_default",
        "retries": 0,
        "serial": True,
        "max_steps": LIMITS.max_steps,
        "max_tools": LIMITS.max_tool_calls,
        "sql_budget": LIMITS.max_sql_queries,
        "limits": [LIMIT_REQUESTS, LIMIT_TOKENS, str(LIMIT_USD)],
        "per_mode_tokens": LIMIT_TOKENS // 2,
        "planning_request_cap": 40,
        "as_invoked": sys.argv,
        "fx_cny_per_usd": str(fx),
        "prices_per_million_cny": RATES,
    }
    with (output / "run_manifest.json").open("x", encoding="utf-8") as stream:
        _line(stream, manifest)
    ledger = PilotLedger(
        output / "budget.sqlite",
        max_requests=LIMIT_REQUESTS,
        max_tokens=LIMIT_TOKENS,
        max_usd=LIMIT_USD,
        scope=f"08d/{MODEL}/{URL}",
    )
    status = {}
    with (output / "provider_usage.jsonl").open("x", encoding="utf-8") as stream:
        journal = RequestJournal(stream, call, secret=secret, fx=fx)
        stop, slice_limit = _run_mode(
            output,
            "planning",
            catalog,
            cases,
            reference,
            journal,
            ledger,
            request_cap=40,
        )
        status["planning"] = str(stop) if stop else "completed"
        used, _, _, pending = ledger.totals()
        if not pending and (not stop or slice_limit) and used < LIMIT_REQUESTS:
            stop, _ = _run_mode(
                output,
                "execution",
                catalog,
                cases,
                reference,
                journal,
                ledger,
                request_cap=min(44, LIMIT_REQUESTS - used),
            )
            status["execution"] = str(stop) if stop else "completed"
        else:
            status["execution"] = "planning_stop"
            for name in ("execution-trace.jsonl", "execution-scores.raw.jsonl"):
                with (output / name).open("x"):
                    pass
    with (output / "scores.jsonl").open("x", encoding="utf-8") as scores:
        for mode in ("planning", "execution"):
            for row in _mode_scores(output, mode, cases, status[mode]):
                _line(scores, row)
    attempts, tokens, held_usd, pending = ledger.totals()
    journal_rows = _read(output / "provider_usage.jsonl")
    measured = [row for row in journal_rows if "estimated_cny" in row]
    with (output / "budget_ledger.json").open("x", encoding="utf-8") as stream:
        _line(
            stream,
            {
                "attempts": attempts,
                "conservative_tokens": tokens,
                "conservative_usd": held_usd,
                "usage_pending": pending,
                "stop": status,
                "rate_basis": "provider usage × public list price",
                "requests_by_mode": Counter(
                    row["mode"] for row in journal_rows if row["event"] == "started"
                ),
                "estimate_cny": sum(
                    (Decimal(row["estimated_cny"]) for row in measured), Decimal(0)
                ),
                "estimate_usd": sum(
                    (Decimal(row["estimated_usd"]) for row in measured), Decimal(0)
                ),
            },
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fx", type=Decimal, required=True)
    parser.add_argument("--execute-authorized", action="store_true")
    args = parser.parse_args()
    if not args.execute_authorized or os.environ.get("RETAIL_LIVE_PILOT") != "1":
        parser.error("Live run requires explicit authorization")
    if args.output.exists() or not Decimal(6) <= args.fx <= Decimal(8):
        parser.error("Use a new output directory and verified FX")
    vars_ = dotenv_values(".env", interpolate=False)
    for key in ("LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY"):
        os.environ[key] = vars_.get(key) or ""
    if os.environ["LLM_PROVIDER"] != "qwen" or os.environ["LLM_BASE_URL"] != URL:
        parser.error("Configured provider or endpoint differs from the approved scope")
    os.environ.pop("OPENAI_LOG", None)
    os.umask(0o077)
    settings = ProviderSettings.approved(HOST, MODEL)
    with settings.client() as client:
        run(
            args.output,
            client.chat.completions.create,
            secret=settings.api_key,
            fx=args.fx,
        )


if __name__ == "__main__":
    main()
