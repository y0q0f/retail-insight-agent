"""Score actual plans, evidence, tools and the API presentation separately."""

import re
from decimal import Decimal

from .business_dataset import filters
from .dataset import ExpectedAnalysis
from .score_delivery import artifact_table_matches
from .scoring import _score_analysis, number_matches, rows_match

SCORER_VERSION = "business-scorer-v2"

PHASES = (
    "intent",
    "routing",
    "planning",
    "tools",
    "sql_data",
    "analysis",
    "delivery",
    "presentation",
)
GUIDED_FALLBACK = "本地演示支持查询"


def _filters(values):
    return sorted(
        (
            item["field"],
            item["operator"],
            tuple(sorted(item["value"]))
            if isinstance(item["value"], list)
            else item["value"],
        )
        for item in values
    )


def _query_scope(scope, dates, result, arguments, order):
    return (
        result.get("metric_id") == scope.metric
        and result.get("dimensions") == scope.dimensions
        and result.get("time_range") == dates
        and _filters(result.get("filters", [])) == _filters(filters(scope))
        and result.get("default_filters") == {"order_status": "delivered"}
        and arguments.get("limit") == scope.limit
        and (
            not scope.sort
            or order == [{"field": scope.metric, "direction": scope.sort}]
        )
    )


def _known_words(contract, answer):
    if not contract.terms:
        return True
    if GUIDED_FALLBACK in answer:
        return False
    if contract.route == "definition":
        return all(word in answer for word in contract.terms)
    return any(word in answer for word in contract.terms)


def _expected_intents(contract):
    if contract.route == "short":
        return {"simple_query"}
    if contract.route == "multi":
        if contract.analysis and contract.analysis.dimension:
            return {"attribution", "report"} if contract.reports else {"attribution"}
        return {"comparison", "report"}
    return {"clarify"} if contract.route == "reset" else {contract.route}


def _intent_matches(contract, actual_intent, events):
    if actual_intent in _expected_intents(contract):
        return True
    return (
        contract.behavior == "clarify"
        and contract.route == "clarify"
        and actual_intent == "simple_query"
        and any(
            stage == "classify_task"
            and output.get("task_type") == actual_intent
            and output.get("context_mode") == "follow_up"
            for stage, output in events
        )
    )


def _orders(observed, events):
    orders = {}
    for event, plan in events:
        if event in {"build_query_plan", "repair_query"}:
            effective = observed.state.get("query_plan") or plan
            orders["query"] = effective.get("order_by", [])
        elif event == "build_task_plan":
            orders.update(
                {
                    step["step_id"]: step.get("arguments", {}).get("order_by", [])
                    for step in plan.get("steps", [])
                    if step.get("tool_name") == "query_data"
                }
            )
    return orders


def _analysis(catalog, contract, reference, key, actual):
    scopes = dict(zip(contract.analysis.roles, contract.queries, strict=True))
    baseline, current = scopes["baseline_total"], scopes["current_total"]
    target = ExpectedAnalysis(
        request={
            "metric_id": baseline.metric,
            "baseline_time_range": catalog.dates(baseline),
            "current_time_range": catalog.dates(current),
            "filters": filters(baseline),
            "dimension": contract.analysis.dimension,
            "top_n": contract.analysis.top_n,
        },
        values=reference["analyses"][key],
        tolerance=Decimal(
            "0.000001" if baseline.metric == "item_sales_aov" else "0.000000000001"
        ),
    )
    return _score_analysis(target, actual)


def _delivery_reference(refs, analysis):
    if analysis is None:
        ref = refs[-1]
        return (
            ref["columns"],
            ref["rows"],
            ref["numeric_columns"],
            Decimal(ref["tolerance"]),
        )
    if analysis["groups"]:
        columns = ["member", "baseline", "current", "delta", "contribution_rate"]
        rows = [[group[field] for field in columns] for group in analysis["groups"]]
    else:
        columns = ["period", "value"]
        rows = [[period, analysis[period]] for period in ("baseline", "current")]
    return columns, rows, columns[1:], Decimal("0.000001")


def _chart(expected, actual, columns, rows, tolerance):
    if not actual or any(
        actual.get(field) != getattr(expected, field)
        for field in ("status", "kind", "x_field", "y_field")
    ):
        return False
    if expected.status == "empty":
        return not actual.get("x") and not actual.get("values")
    x, y = columns.index(expected.x_field), columns.index(expected.y_field)
    return actual.get("x") == [row[x] for row in rows] and all(
        len(values := actual.get(field, [])) == len(rows)
        and all(
            number_matches(row[y], value, tolerance)
            for row, value in zip(rows, values, strict=True)
        )
        for field in ("y", "values")
    )


def _query_presentation(ref, scope, dates, section):
    evidence, table = section["evidence"], section["table"]
    return (
        table["columns"] == ref["columns"]
        and rows_match(
            ref["rows"],
            table["rows"],
            ref["columns"],
            ref["numeric_columns"],
            Decimal(ref["tolerance"]),
        )
        and evidence["metric_id"] == scope.metric
        and evidence["time_ranges"] == [dates]
        and _filters(evidence["filters"]) == _filters(filters(scope))
        and bool(evidence["queries"][0]["sql"])
    )


def _amount_in_answer(ref, answer):
    if len(ref["columns"]) != 1 or len(ref["rows"]) != 1 or ref["rows"][0][0] is None:
        return True
    target = ref["rows"][0][0]
    tokens = re.findall(r"-?[0-9][0-9,]*(?:\.[0-9]+)?", answer)
    return any(
        number_matches(target, token.replace(",", ""), Decimal(ref["tolerance"]))
        for token in tokens
    )


def score(
    catalog, contract, reference, key, observed, events, api_reply, read_artifact
):
    response = observed.response
    records = response.tool_call_records
    sql_records = [record for record in records if record.tool_name == "query_data"]
    route = response.route
    actual_intent = observed.state.get("intent")
    api_status, answer = api_reply["status"], api_reply["answer"]
    checks = {
        "intent": {"type": _intent_matches(contract, actual_intent, events)},
        "routing": {"route": route == contract.route},
        "tools": {
            "order": [record.tool_name for record in records] == contract.tool_order
        },
    }
    if contract.behavior in {"clarify", "reject"}:
        status = (
            api_status == "needs_clarification"
            if contract.behavior == "clarify"
            else api_status in {"needs_clarification", "failed"}
        )
        checks["routing"]["reason"] = _known_words(contract, answer)
        checks["presentation"] = {
            "status": status,
            "no_fabricated_data": not api_reply.get("table"),
        }
        checks["sql_data"] = {
            "sql_calls": observed.state.get("sql_queries_used")
            == contract.tool_order.count("query_data")
        }
        if contract.error:
            checks["tools"]["error"] = (api_reply.get("error") or {}).get(
                "code"
            ) == contract.error
        return checks

    if contract.route == "definition":
        payload = (
            observed.result(records[-1].step_id).get("definition") if records else None
        )
        checks["planning"] = {
            "metric": bool(payload) and payload.get("metric_id") == contract.metric
        }
    if contract.queries:
        orders = _orders(observed, events)
        refs = [
            reference["queries"][f"{key}/{index}"]
            for index in range(1, len(contract.queries) + 1)
        ]
        checks["planning"] = {}
        checks["sql_data"] = {
            "sql_calls": observed.state.get("sql_queries_used") == len(refs)
        }
        for index, (scope, ref) in enumerate(zip(contract.queries, refs, strict=True)):
            record = sql_records[index] if index < len(sql_records) else None
            result = observed.result(record.step_id) if record else {}
            checks["planning"][f"query_{index + 1}_scope"] = bool(
                record
            ) and _query_scope(
                scope,
                catalog.dates(scope),
                result,
                record.arguments,
                orders.get(record.step_id),
            )
            checks["sql_data"][f"query_{index + 1}_rows"] = (
                bool(result.get("executed_sql"))
                and result.get("columns") == ref["columns"]
                and rows_match(
                    ref["rows"],
                    result.get("rows"),
                    ref["columns"],
                    ref["numeric_columns"],
                    Decimal(ref["tolerance"]),
                )
            )
        if not contract.analysis:
            api_sections = api_reply.get("sections", [])
            checks["presentation"] = {
                "sections": len(api_sections) == len(refs)
                and all(
                    _query_presentation(ref, scope, catalog.dates(scope), section)
                    for section, ref, scope in zip(
                        api_sections, refs, contract.queries, strict=True
                    )
                )
            }
            if len(refs) == 1 and contract.behavior == "success":
                checks["presentation"]["answer_amount"] = _amount_in_answer(
                    refs[0], answer
                )
        if contract.analysis:
            analysis_record = next(
                (
                    record
                    for record in records
                    if record.tool_name == "analyze_metric_change"
                ),
                None,
            )
            raw = observed.result(analysis_record.step_id) if analysis_record else {}
            checks["analysis"] = _analysis(catalog, contract, reference, key, raw)
            values = reference["analyses"][key]
            columns, rows, numeric, tolerance = _delivery_reference(refs, values)
            sections = api_reply.get("sections", [])
            summary = sections[0] if len(sections) == 1 else {}
            table = summary.get("table", {})
            headline = summary.get("headline", {})
            checks["presentation"] = {
                "analysis_table": table.get("columns") == columns
                and rows_match(rows, table.get("rows"), columns, numeric, tolerance),
                "analysis_headline": all(
                    key in headline
                    and number_matches(values[key], headline[key], tolerance)
                    for key in ("baseline", "current", "delta", "growth_rate")
                ),
                "analysis_evidence": len(summary.get("evidence", {}).get("queries", []))
                == len(refs),
            }
        if contract.chart or contract.reports:
            columns, rows, numeric, tolerance = _delivery_reference(
                refs, reference["analyses"].get(key)
            )
            checks["delivery"] = {}
            if expected := contract.chart:
                checks["delivery"]["chart"] = _chart(
                    expected, api_reply.get("chart"), columns, rows, tolerance
                )
            for format in contract.reports:
                artifacts = [
                    item for item in api_reply["artifacts"] if item["format"] == format
                ]
                content = read_artifact(artifacts[0]) if len(artifacts) == 1 else None
                checks["delivery"][format] = bool(content) and artifact_table_matches(
                    format, content, columns, rows, numeric, tolerance, rows_match
                )
    checks.setdefault("presentation", {}).update(
        {
            "status": api_status == "completed"
            and (
                response.status == "empty"
                if contract.behavior == "empty"
                else response.status == "success"
            ),
            "expected_explanation": _known_words(contract, answer),
        }
    )
    return checks


def diagnose(checks):
    return next(
        (phase for phase in PHASES if not all(checks.get(phase, {}).values())), None
    )
