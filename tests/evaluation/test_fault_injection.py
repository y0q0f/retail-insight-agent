import json
from decimal import Decimal
from pathlib import Path
from shutil import copyfile

import duckdb
import pytest

from retail_insight_agent.agent import AgentLimits, open_agent
from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.delivery.artifacts import ArtifactStore
from retail_insight_agent.evaluation.dataset import (
    ExpectedAnalysis,
    ExpectedChart,
    ExpectedQuery,
    ExpectedReport,
    ExpectedTurn,
    MockReply,
    ReferenceEvidence,
)
from retail_insight_agent.evaluation.mock import ScriptedPlanner
from retail_insight_agent.evaluation.reference import (
    ReferenceQuery,
    execute_reference,
    fingerprint,
    reference_change,
)
from retail_insight_agent.evaluation.scoring import observe_turn, score_turn
from retail_insight_agent.query import QueryPlan, QueryTools
from retail_insight_agent.query.views import install_query_view
from retail_insight_agent.semantic.indexer import rebuild_index
from retail_insight_agent.semantic.retriever import Retriever

ROOT = Path(__file__).resolve().parents[2]
JUNE = {"start": "2018-06-01", "end": "2018-07-01"}
JULY = {"start": "2018-07-01", "end": "2018-08-01"}
SALES = "item_sales_amount"
ORDERS = "completed_order_count"
SP = {"field": "customer_state", "operator": "eq", "value": "SP"}
SUM = "SUM(i.price)"
COUNT = "COUNT(DISTINCT o.order_id)"
SQL_TAIL = """
FROM ods.order_items i
JOIN ods.orders o ON o.order_id = i.order_id
WHERE o.order_status = ? AND o.order_purchase_timestamp >= CAST(? AS TIMESTAMP)
AND o.order_purchase_timestamp < CAST(? AS TIMESTAMP)
"""
SALES_SQL = f"SELECT {SUM} AS {SALES} {SQL_TAIL}"
COUNT_SQL = f"SELECT {COUNT} AS {ORDERS} {SQL_TAIL}"
FILTER_SQL = f"""
SELECT {SUM} AS {SALES}
FROM ods.order_items i
JOIN ods.orders o ON o.order_id = i.order_id
JOIN ods.customers c ON c.customer_id = o.customer_id
WHERE o.order_status = ? AND o.order_purchase_timestamp >= CAST(? AS TIMESTAMP)
AND o.order_purchase_timestamp < CAST(? AS TIMESTAMP) AND c.customer_state = ?
"""
GROUPS_SQL = f"""
SELECT COALESCE(t.product_category_name_english, 'UNKNOWN') AS product_category,
       {SUM} AS {SALES}
FROM ods.order_items i
JOIN ods.orders o ON o.order_id = i.order_id
JOIN ods.products p ON p.product_id = i.product_id
LEFT JOIN ods.category_translation t ON t.product_category_name = p.product_category_name
WHERE o.order_status = ? AND o.order_purchase_timestamp >= CAST(? AS TIMESTAMP)
AND o.order_purchase_timestamp < CAST(? AS TIMESTAMP)
GROUP BY product_category ORDER BY product_category
"""


@pytest.fixture
def isolated_agent(synthetic_olist, tmp_path):
    warehouse = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, warehouse, synthetic=True)
    reference = warehouse / DATABASE_NAME
    runtime = tmp_path / "runtime.duckdb"
    copyfile(reference, runtime)
    install_query_view(runtime)
    index = tmp_path / "index"
    rebuild_index(runtime, ROOT, index)
    planner = ScriptedPlanner()
    artifacts = ArtifactStore(tmp_path)
    with open_agent(
        QueryTools(runtime, ROOT),
        Retriever(index),
        planner,
        checkpoint_path=tmp_path / "checkpoint.sqlite",
        limits=AgentLimits(max_tool_calls=9, max_steps=8),
        artifact_store=artifacts,
    ) as agent:
        yield reference, agent, planner, artifacts


def bindings(dates, *extra):
    return ("delivered", dates["start"], dates["end"], *extra)


def evidence(reference, key, sql, parameters, metric):
    rows = execute_reference(
        reference,
        {key: ReferenceQuery(sql, parameters, (metric,), Decimal(0))},
        expected_sha256=fingerprint(reference),
    )
    return ReferenceEvidence.model_validate_json(json.dumps(rows[key]))


@pytest.mark.parametrize(
    ("fault", "metric", "sql", "conditions", "filter_"),
    [
        ("freight", SALES, SALES_SQL, bindings(JULY), None),
        ("distinct", ORDERS, COUNT_SQL, bindings(JULY), None),
        ("right_closed", SALES, SALES_SQL, bindings(JULY), None),
        ("state", SALES, FILTER_SQL, bindings(JULY, "SP"), SP),
    ],
)
def test_wrong_query_values_fail_even_when_the_agent_reports_success(
    isolated_agent, monkeypatch, fault, metric, sql, conditions, filter_
):
    reference, agent, planner, _ = isolated_agent
    sha = fingerprint(reference)
    plan = QueryPlan(
        metric_id=metric, time_range=JULY, filters=[filter_] if filter_ else []
    )
    oracle = evidence(reference, "query", sql, conditions, metric)
    target = ExpectedTurn(
        intent="simple_query",
        route="short",
        status="success",
        tools=["retrieve_knowledge", "query_data"],
        business_sql_calls=1,
        queries=[ExpectedQuery(step="query", plan=plan, reference=oracle)],
    )
    frozen = target.model_dump_json()
    planner.set_reply(
        MockReply(
            intent={"task_type": "simple_query"},
            query=plan.model_dump(mode="json"),
        )
    )
    question = "合成测试中 2018 年 7 月指标结果是多少？"
    assert all(score_turn(target, observe_turn(agent, "control", question)).values())

    bad_sql, bad_conditions = {
        "freight": (sql.replace(SUM, "SUM(i.price + i.freight_value)"), conditions),
        "distinct": (sql.replace(COUNT, "COUNT(o.order_id)"), conditions),
        "right_closed": (sql.replace(" < CAST", " <= CAST"), conditions),
        "state": (sql, (*conditions[:-1], "RJ")),
    }[fault]
    with duckdb.connect(
        str(reference), read_only=True, config={"enable_external_access": False}
    ) as connection:
        bad_rows = [
            list(row) for row in connection.execute(bad_sql, bad_conditions).fetchall()
        ]
    query_tools = agent.workflow.tools.query_tools
    original = query_tools.query_data

    def altered_query(plan):
        valid = original(plan)
        # Preserve the successful SQL evidence and metadata to exercise numerical checks.
        return valid.model_copy(update={"rows": bad_rows})

    monkeypatch.setattr(query_tools, "query_data", altered_query)
    checks = score_turn(target, observe_turn(agent, "injected", question))
    assert {key for key, ok in checks.items() if not ok} == {"query.rows"}
    assert target.model_dump_json() == frozen
    assert fingerprint(reference) == sha


def test_real_tool_results_and_delivery_then_tampered_contribution(
    isolated_agent, monkeypatch
):
    reference, agent, planner, artifacts = isolated_agent
    steps, expected_queries = [], []
    refs = {}
    for period, dates in (("baseline", JUNE), ("current", JULY)):
        for shape in ("total", "groups"):
            key = f"{period}_{shape}"
            refs[key] = key
            plan = QueryPlan(
                metric_id=SALES,
                time_range=dates,
                dimensions=["product_category"] if shape == "groups" else [],
            )
            sql = GROUPS_SQL if shape == "groups" else SALES_SQL
            expected_queries.append(
                ExpectedQuery(
                    step=key,
                    plan=plan,
                    reference=evidence(reference, key, sql, bindings(dates), SALES),
                )
            )
            steps.append(
                {
                    "step_id": key,
                    "tool_name": "query_data",
                    "purpose": "取数",
                    "arguments": plan.model_dump(mode="json"),
                }
            )
    request = {
        "metric_id": SALES,
        "baseline_time_range": JUNE,
        "current_time_range": JULY,
        "dimension": "product_category",
        "top_n": 2,
    }
    steps.extend(
        [
            {
                "step_id": "analysis",
                "tool_name": "analyze_metric_change",
                "purpose": "对账",
                "arguments": {**request, "query_refs": refs},
                "depends_on": list(refs),
            },
            {
                "step_id": "chart",
                "tool_name": "create_chart",
                "purpose": "图表",
                "arguments": {
                    "source_step_id": "analysis",
                    "kind": "bar",
                    "x_field": "member",
                    "y_field": "delta",
                },
                "depends_on": ["analysis"],
            },
            *[
                {
                    "step_id": fmt,
                    "tool_name": "export_report",
                    "purpose": "导出",
                    "arguments": {"source_step_id": "analysis", "format": fmt},
                    "depends_on": ["analysis"],
                }
                for fmt in ("xlsx", "pdf")
            ],
        ]
    )
    planner.set_reply(
        MockReply(
            intent={"task_type": "attribution"},
            task={
                "task_type": "attribution",
                "goal": "两期对比",
                "expected_output": "图表和报告",
                "steps": steps,
            },
        )
    )
    by_step = {q.step: q.reference.model_dump() for q in expected_queries}
    values = reference_change(
        by_step["baseline_total"],
        by_step["current_total"],
        by_member=(by_step["baseline_groups"], by_step["current_groups"]),
        top_n=2,
    )
    target = ExpectedTurn(
        intent="attribution",
        route="multi",
        status="success",
        business_sql_calls=4,
        tools=[step["tool_name"] for step in steps],
        task_steps=[[step["step_id"], step["tool_name"]] for step in steps],
        queries=expected_queries,
        analysis=ExpectedAnalysis(
            request=request, values=values, tolerance=Decimal("1e-12")
        ),
        chart=ExpectedChart(
            step="chart", x_field="member", y_field="delta", kind="bar"
        ),
        reports=[ExpectedReport(step=f, format=f) for f in ("xlsx", "pdf")],
        arguments={
            "analysis": {
                "metric_id": SALES,
                "dimension": "product_category",
                "query_refs": refs,
            },
            "chart": steps[5]["arguments"],
            "xlsx": steps[6]["arguments"],
            "pdf": steps[7]["arguments"],
        },
    )
    frozen, sha = target.model_dump_json(), fingerprint(reference)
    text = "对比两期销售额并按类目拆解和交付。"
    checks = score_turn(
        target, observe_turn(agent, "control", text), read_artifact=artifacts.read
    )
    assert all(checks.values()), {name: ok for name, ok in checks.items() if not ok}

    registry = agent.workflow.tools
    original = registry.run

    def altered_analysis(step, *args, **kwargs):
        result = original(step, *args, **kwargs)
        if step.step_id != "analysis":
            return result
        result.groups[0].delta += Decimal(1)
        return result

    monkeypatch.setattr(registry, "run", altered_analysis)
    checks = score_turn(
        target, observe_turn(agent, "injected", text), read_artifact=artifacts.read
    )
    assert {key for key, ok in checks.items() if not ok} == {
        "analysis.groups",
        "chart.content",
        "xlsx.content",
        "pdf.content",
    }
    assert target.model_dump_json() == frozen
    assert fingerprint(reference) == sha


def test_multiturn_inheritance_and_session_isolation(isolated_agent):
    from retail_insight_agent.evaluation.dataset import EvalCase
    from retail_insight_agent.evaluation.scoring import score_case

    reference, agent, planner, _ = isolated_agent
    june = QueryPlan(metric_id=SALES, time_range=JUNE, filters=[SP])
    july = QueryPlan(metric_id=SALES, time_range=JULY, filters=[SP])
    intended_primary = []
    for dates, plan in ((JUNE, june), (JULY, july)):
        intended_primary.append(
            ExpectedTurn(
                intent="simple_query",
                route="short",
                status="success",
                tools=["retrieve_knowledge", "query_data"],
                business_sql_calls=1,
                queries=[
                    ExpectedQuery(
                        step="query",
                        plan=plan,
                        reference=evidence(
                            reference, "query", FILTER_SQL, bindings(dates, "SP"), SALES
                        ),
                    ),
                ],
            )
        )
    case = EvalCase(
        case_id="synthetic-turn",
        category="multi_turn",
        data_version="olist-phase01-1cd24fcb88b11113",
        split="dev",
        turns=[
            {
                "question": "查六月 SP 销售额。",
                "mock": {
                    "intent": {"task_type": "simple_query"},
                    "query": {"metric_id": SALES, "time_range": JUNE, "filters": [SP]},
                },
                "expected": intended_primary[0],
            },
            {
                "question": "改成七月。",
                "session": "secondary",
                "mock": {
                    "intent": {
                        "task_type": "simple_query",
                        "context_mode": "follow_up",
                    },
                    "query": {"time_range": JULY},
                },
                "expected": {
                    "intent": "simple_query",
                    "route": "clarify",
                    "status": "needs_clarification",
                    "error": "semantic_ambiguity",
                    "tools": [],
                    "business_sql_calls": 0,
                },
            },
            {
                "question": "原会话改成七月。",
                "mock": {
                    "intent": {
                        "task_type": "simple_query",
                        "context_mode": "follow_up",
                    },
                    "query": {"time_range": JULY},
                },
                "expected": intended_primary[1],
            },
        ],
    )
    assert all(all(turn.values()) for turn in score_case(agent, planner, case))


def test_rejected_dimension_does_not_reach_query_tool(isolated_agent, monkeypatch):
    _, agent, planner, _ = isolated_agent
    planner.set_reply(
        MockReply(
            intent={"task_type": "simple_query"},
            query={
                "metric_id": SALES,
                "time_range": JULY,
                "dimensions": ["payment_type"],
            },
        )
    )
    target = ExpectedTurn(
        intent="simple_query",
        route="short",
        status="error",
        error="unknown_dimension",
        tools=["retrieve_knowledge"],
        business_sql_calls=0,
    )
    query_tools = agent.workflow.tools.query_tools
    called = []

    def unexpected_query(plan):
        called.append(plan)
        raise AssertionError("Rejected request reached query_data")

    monkeypatch.setattr(query_tools, "query_data", unexpected_query)
    assert all(
        score_turn(
            target, observe_turn(agent, "rejected", "按支付方式查销售额。")
        ).values()
    )
    assert not called
