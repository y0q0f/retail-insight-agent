"""Plan a capped model pilot. The default preflight performs no provider calls."""

import argparse
import json
import os
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from langgraph.runtime import Runtime
from run_business_evaluation import FOLDER, ROOT, _line, _load, source_fingerprint

from retail_insight_agent.agent.models import AgentIssue, AgentLimits, Intent, TaskPlan
from retail_insight_agent.agent.planning import (
    PlanningContext,
    merge_query,
    parse_json,
)
from retail_insight_agent.agent.provenance import verify_query_semantics
from retail_insight_agent.agent.runtime import Turn
from retail_insight_agent.agent.tools import ToolRegistry
from retail_insight_agent.agent.workflow import Workflow
from retail_insight_agent.api.planner_settings import ProviderSettings
from retail_insight_agent.delivery.artifacts import ArtifactStore
from retail_insight_agent.evaluation.business_dataset import Catalog, filters
from retail_insight_agent.evaluation.business_runner import (
    run_business_cases,
    summarize,
)
from retail_insight_agent.evaluation.business_score import (
    SCORER_VERSION,
    _expected_intents,
    _filters,
)
from retail_insight_agent.evaluation.business_trace import _plan_fields
from retail_insight_agent.evaluation.pilot_ledger import (
    MAX_REQUESTS,
    MAX_TOKENS,
    MAX_USD,
)
from retail_insight_agent.evaluation.provider_pilot import (
    INPUT_CAP,
    OUTPUT_CAP,
    PROMPT_VERSION,
    REQUESTS_PER_MODE,
    ProviderPlanner,
)
from retail_insight_agent.evaluation.reference import fingerprint
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.models import QueryIssue, QueryPlan
from retail_insight_agent.query.plan_validator import validate_plan
from retail_insight_agent.semantic.retriever import Retriever

PILOT = (
    "BAS-01",
    "BAS-02",
    "BAS-03",
    "FLT-02",
    "RNK-01",
    "GRP-01",
    "CTX-02",
    "CTX-07",
    "CMP-02",
    "CTR-01",
    "CHT-01",
    "EXP-04",
    "KNO-02",
    "CLR-02",
    "CLR-07",
    "UNS-01",
    "UNS-07",
    "EDG-03",
)
SMOKE = ("BAS-01", "FLT-02", "CLR-07")
FIRST = ("BAS-01", "FLT-02", "CLR-07", "UNS-01", "CTX-07")


def _planned(
    planner,
    tools,
    registry,
    retriever,
    message,
    previous,
    pending,
    emit,
    *,
    provenance,
    request_id,
    limits=None,
):
    intent = parse_json(
        planner.classify(PlanningContext(message, previous, pending_question=pending)),
        Intent,
    )
    emit("classify_task", intent)
    workflow = Workflow(
        registry,
        planner,
        limits or AgentLimits(max_steps=6, max_tool_calls=6, max_repairs=0),
    )
    turn = Turn(
        message=message,
        deadline=perf_counter() + 15,
        intent=intent,
        previous=previous,
        pending_question=pending,
        previous_provenance=provenance,
        request_id=request_id,
    )
    runtime = Runtime(context=turn)
    route_state = workflow.merge_context({}, runtime)
    if route_state.get("status") == "needs_clarification":
        return intent, "clarify", None, [], previous, turn.clarification, provenance
    if route_state.get("route") == "reset":
        return intent, "reset", None, [], None, None, {}
    if error := route_state.get("error_category"):
        raise AgentIssue(error, "Pilot scope rejected.")
    prior = turn.previous
    if intent.task_type == "definition":
        registry.prepare(
            "definition", "get_metric_definition", {"metric_id": intent.metric_id}
        )
        return (
            intent,
            "definition",
            None,
            ["get_metric_definition"],
            previous,
            None,
            provenance,
        )
    if intent.task_type == "simple_query":
        scope = turn.approved_query_scope
        docs = tuple(
            {"doc_id": hit.document.doc_id, "title": hit.document.title}
            for hit in retriever.search(message)
        )
        patch = parse_json(
            planner.build_query_plan(
                PlanningContext(
                    message,
                    prior,
                    docs,
                    pending_question=pending,
                    approved_query_scope=scope,
                )
            ),
            QueryPlan,
        )
        emit("build_query_plan", patch)
        plan = merge_query(
            prior,
            patch,
            intent.model_copy(
                update={"replace_dimensions": True, "replace_filters": True}
            ),
        )
        if plan.clarification_question:
            return (
                intent,
                "clarify",
                None,
                ["retrieve_knowledge"],
                previous,
                plan.clarification_question,
                provenance,
            )
        verify_query_semantics(scope, plan)
        validate_plan(plan, tools.metrics, tools.limits)
        return (
            intent,
            "short",
            [plan],
            ["retrieve_knowledge", "query_data"],
            plan,
            None,
            turn.provenance,
        )

    schema = {
        name: input_model.model_json_schema()
        for name, input_model in registry.input_models.items()
    }
    task = parse_json(
        planner.build_task_plan(
            PlanningContext(
                message, prior, tool_schemas=schema, pending_question=pending
            )
        ),
        TaskPlan,
    )
    emit("build_task_plan", task)
    turn.task = task
    validation = workflow.validate_task_plan(
        {"tool_calls_used": 0, "sql_queries_used": 0}, runtime
    )
    if validation.get("error_category"):
        raise AgentIssue(validation["error_category"], "Pilot TaskPlan rejected.")
    queries = [
        step.arguments
        for step in runtime.context.steps
        if isinstance(step.arguments, QueryPlan)
    ]
    return (
        intent,
        "multi",
        queries,
        [step.tool_name for step in task.steps],
        None,
        None,
        {},
    )


def _scope_matches(catalog, scope, query):
    return (
        query.metric_id == scope.metric
        and query.dimensions == scope.dimensions
        and query.limit == scope.limit
        and query.time_range is not None
        and query.time_range.model_dump(mode="json") == catalog.dates(scope)
        and _filters([entry.model_dump() for entry in query.filters])
        == _filters(filters(scope))
        and (
            not scope.sort
            or [item.model_dump() for item in query.order_by]
            == [{"field": scope.metric, "direction": scope.sort}]
        )
    )


def _planning(
    catalog, cases, planner_factory, trace, scores, *, begin_turn=None, limits=None
):
    tools = QueryTools(ROOT / "data/warehouse/retailinsight.duckdb", ROOT)
    retriever = Retriever(ROOT / "data/vector")
    planner = planner_factory(tools)
    with TemporaryDirectory(prefix="retail-planning-only-") as temporary:
        registry = ToolRegistry(tools, retriever, ArtifactStore(Path(temporary)))
        for case in cases:
            contexts = {}
            provenances = {}
            pending_questions = {}
            for index, (user, expected) in enumerate(
                zip(case.inputs, case.expected, strict=True), 1
            ):
                if begin_turn:
                    begin_turn(case.case_id, index)
                started = perf_counter()
                before = len(planner.budget.usage)
                prior = contexts.get(user.session)
                provider_start = len(planner.events)
                pending = pending_questions.pop(user.session, None)
                stages = []

                def emit(stage, model, stages=stages):
                    stages.append(
                        {
                            "stage": stage,
                            **_plan_fields(
                                stage, model.model_dump(mode="json"), model=True
                            ),
                        }
                    )

                checks = {}
                error = None
                route = None
                clarification = None
                try:
                    (
                        intent,
                        route,
                        queries,
                        planned_tools,
                        next_context,
                        clarification,
                        next_provenance,
                    ) = _planned(
                        planner,
                        tools,
                        registry,
                        retriever,
                        user.message,
                        prior,
                        pending,
                        emit,
                        provenance=provenances.get(user.session, {}),
                        request_id=f"{case.case_id}/{index}",
                        limits=limits,
                    )
                    contexts[user.session] = next_context
                    provenances[user.session] = next_provenance
                    if route == "clarify":
                        pending_questions[user.session] = user.message
                    checks = {
                        "intent": intent.task_type in _expected_intents(expected)
                        or (
                            expected.route == "clarify"
                            and intent.context_mode == "follow_up"
                            and prior is None
                        ),
                        "route": route == expected.route,
                        "planned_tools": planned_tools == expected.tool_order,
                        "query_scope": len(queries or []) == len(expected.queries)
                        and all(
                            _scope_matches(catalog, scope, query)
                            for scope, query in zip(
                                expected.queries, queries or [], strict=True
                            )
                        ),
                    }
                    if expected.metric:
                        checks["definition_metric"] = (
                            intent.metric_id == expected.metric
                        )
                    if route == "clarify" and expected.terms:
                        checks["clarification_reason"] = any(
                            term in (clarification or "") for term in expected.terms
                        )
                except (AgentIssue, QueryIssue, ValueError) as issue:
                    error = getattr(issue, "category", "invalid_plan")
                _line(
                    trace,
                    {
                        "case_id": case.case_id,
                        "turn": index,
                        "mode": "real_planning",
                        "planning": stages,
                        "route": route,
                        "clarification": clarification,
                        "error": error,
                        "business_sql_calls": 0,
                        "elapsed_ms": round((perf_counter() - started) * 1000, 3),
                        "usage": planner.budget.usage[before:],
                        "model_calls": len(planner.events) - provider_start,
                        "planner_source": "model",
                        "local_fallback": False,
                        "provider_events": planner.events[provider_start:],
                    },
                )
                _line(
                    scores,
                    {
                        "case_id": case.case_id,
                        "turn": index,
                        "checks": checks,
                        "error": error,
                        "passed": not error and bool(checks) and all(checks.values()),
                    },
                )
                if planner.stop_reason:
                    return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["planning", "e2e"])
    parser.add_argument(
        "--subset", default="first", choices=["smoke", "first", "all", "remaining"]
    )
    parser.add_argument(
        "--case-id", action="append", help="Optional selected Pilot IDs"
    )
    parser.add_argument("--execute-authorized", action="store_true")
    parser.add_argument("--verified-byte-token-bound", action="store_true")
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--approved-host")
    parser.add_argument("--approved-model")
    parser.add_argument(
        "--max-requests", type=int, help="Shared request cap across all batches"
    )
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    parser.add_argument("--budget-ledger", type=Path)
    for name in ("max-usd", "input-usd-per-million", "output-usd-per-million"):
        parser.add_argument(f"--{name}", type=Decimal)
    args = parser.parse_args()
    catalog = Catalog(FOLDER, development_only=True)
    ids = {
        "smoke": SMOKE,
        "first": FIRST,
        "all": PILOT,
        "remaining": tuple(
            identifier for identifier in PILOT if identifier not in SMOKE
        ),
    }[args.subset]
    if args.case_id:
        if not set(args.case_id) <= set(ids):
            parser.error("Selected cases must belong to the requested Pilot subset")
        ids = tuple(identifier for identifier in ids if identifier in args.case_id)
    cases = [catalog.select("dev", case_id=identifier)[0] for identifier in ids]
    frozen, reference = _load(catalog, args.reference, cases)
    warehouse = ROOT / "data/warehouse/retailinsight.duckdb"
    if fingerprint(warehouse) != catalog.manifest["warehouse_sha256"]:
        raise ValueError("Pilot warehouse hash differs")
    turns = sum(len(case.inputs) for case in cases)
    summary = {
        "status": "not_run",
        "mode": args.mode,
        "subset": args.subset,
        "cases": list(ids),
        "turns": turns,
        "request_ceiling": min(2 * turns, REQUESTS_PER_MODE),
        "input_cap_per_request": INPUT_CAP,
        "output_cap_per_request": OUTPUT_CAP,
        "prompt_version": PROMPT_VERSION,
        "reference_sha256": frozen["oracle_sha256"],
        "provider_requests": 0,
        "hard_total_requests": MAX_REQUESTS,
        "hard_total_tokens": MAX_TOKENS,
        "hard_total_usd": str(MAX_USD),
        "temperature": 0,
        "tool_cap_per_turn": 6,
        "warehouse_sha256": fingerprint(warehouse),
        "scorer_version": SCORER_VERSION,
        "source_sha256": source_fingerprint(ROOT / "src/retail_insight_agent"),
    }
    if not args.execute_authorized:
        print(json.dumps(summary, indent=2))
        return 0

    if os.environ.get("RETAIL_LIVE_PILOT") != "1" or not args.verified_byte_token_bound:
        parser.error(
            "Live execution requires explicit enablement and verified token accounting"
        )
    if (
        args.output is None
        or args.output.exists()
        or args.budget_ledger is None
        or not args.max_requests
        or any(
            price is None or not price.is_finite() or price <= 0
            for price in (
                args.max_usd,
                args.input_usd_per_million,
                args.output_usd_per_million,
            )
        )
    ):
        parser.error("Live execution needs new output and shared approved billing caps")
    try:
        settings = ProviderSettings.approved(args.approved_host, args.approved_model)
        budget = settings.budget(
            args.budget_ledger,
            args.max_requests,
            args.max_tokens,
            args.max_usd,
            args.input_usd_per_million,
            args.output_usd_per_million,
            mode_cap=summary["request_ceiling"],
        )
    except ValueError:
        parser.error("Live configuration does not match approved provider and caps")
    args.output.mkdir(parents=True)
    records = []
    planner = None
    with (
        settings.client() as client,
        (args.output / "trace.jsonl").open("x", encoding="utf-8") as trace,
        (args.output / "scores.jsonl").open("x", encoding="utf-8") as scores,
    ):

        def factory(tools):
            nonlocal planner
            planner = ProviderPlanner(
                client.chat.completions.create, settings.model, tools.metrics, budget
            )
            return planner

        if args.mode == "planning":
            _planning(catalog, cases, factory, trace, scores)
        else:

            def append_case(case):
                records.append(case)
                _line(scores, case)

            run_business_cases(
                catalog,
                cases,
                reference,
                ROOT,
                lambda row: _line(trace, row),
                append_case,
                planner_factory=factory,
            )
    summary.update(
        status="blocked" if planner and planner.stop_reason else "executed",
        model=settings.model,
        provider=settings.provider,
        stop_reason=planner.stop_reason if planner else None,
        measured_tokens=budget.measured_tokens,
        metered_usd=str(budget.metered_usd) if budget.usage_verified else None,
        observed_attempts=len(planner.events) if planner else 0,
        provider_requests=budget.reservations,
        reserved_usd=str(budget.reserved_usd),
        usage=budget.usage,
    )
    if records:
        summary["scores"] = summarize(records)
    (args.output / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
