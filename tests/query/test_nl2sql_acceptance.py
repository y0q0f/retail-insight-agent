import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest

from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.models import ErrorCategory, QueryIssue
from retail_insight_agent.semantic.indexer import rebuild_index
from retail_insight_agent.semantic.retriever import Retriever

ROOT = Path(__file__).resolve().parents[2]
SALES = "item_sales_amount"
ORDERS = "completed_order_count"
AOV = "item_sales_aov"
JULY = ("2018-07-01", "2018-08-01")
JUNE = ("2018-06-01", "2018-07-01")
AUGUST = ("2018-08-01", "2018-09-01")
ALL = ("2018-06-01", "2018-09-01")


def plan(metric=SALES, dates=JULY, *, dimensions=(), filters=(), order=(), limit=None):
    return {
        "metric_id": metric,
        "time_range": dict(zip(("start", "end"), dates, strict=True)),
        "dimensions": list(dimensions),
        "filters": [
            {"field": field, "operator": operator, "value": value}
            for field, operator, value in filters
        ],
        "order_by": [
            {"field": field, "direction": direction} for field, direction in order
        ],
        "limit": limit,
    }


def amount(value):
    return Decimal(value)


# Handwritten plans and expected results from the fixture CSV rows, independent of compiled SQL.
CASES = [
    ("七月商品销售额是多少？", plan(), [[amount("90.90")]]),
    ("六月份商品销售额是多少？", plan(dates=JUNE), [[amount("10.10")]]),
    ("八月份商品销售额是多少？", plan(dates=AUGUST), [[amount("100.00")]]),
    ("六月至八月总商品销售额？", plan(dates=ALL), [[amount("201.00")]]),
    (
        "七月按买家州的商品销售额？",
        plan(dimensions=("customer_state",)),
        [["SP", amount("90.90")]],
    ),
    (
        "七月按品类的商品销售额？",
        plan(dimensions=("product_category",)),
        [["UNKNOWN", amount("70.70")], ["furniture", amount("20.20")]],
    ),
    (
        "七月各卖家的商品销售额？",
        plan(dimensions=("seller_id",)),
        [["s1", amount("50.50")], ["s2", amount("40.40")]],
    ),
    (
        "七月销售额最高的卖家及金额？",
        plan(dimensions=("seller_id",), order=((SALES, "desc"),), limit=1),
        [["s1", amount("50.50")]],
    ),
    (
        "七月商品销售额最少的卖家及金额？",
        plan(dimensions=("seller_id",), order=((SALES, "asc"),), limit=1),
        [["s2", amount("40.40")]],
    ),
    (
        "七月 UNKNOWN 品类的商品销售额？",
        plan(filters=(("product_category", "eq", "UNKNOWN"),)),
        [[amount("70.70")]],
    ),
    (
        "七月排除家具类目的商品销售额？",
        plan(filters=(("product_category", "ne", "furniture"),)),
        [[amount("70.70")]],
    ),
    (
        "七月 s1 和 s2 两个卖家的合计商品销售额？",
        plan(filters=(("seller_id", "in", ["s1", "s2"]),)),
        [[amount("90.90")]],
    ),
    (
        "六月至八月 SP 州的商品销售额？",
        plan(dates=ALL, filters=(("customer_state", "eq", "SP"),)),
        [[amount("101.00")]],
    ),
    (
        "七月 SP 州 s2 的商品销售额？",
        plan(filters=(("customer_state", "eq", "SP"), ("seller_id", "eq", "s2"))),
        [[amount("40.40")]],
    ),
    (
        "七月商品销售额同时按州和卖家分组？",
        plan(dimensions=("customer_state", "seller_id")),
        [["SP", "s1", amount("50.50")], ["SP", "s2", amount("40.40")]],
    ),
    ("七月有多少已送达订单？", plan(ORDERS), [[1]]),
    ("六月至八月有多少已送达订单？", plan(ORDERS, ALL), [[3]]),
    (
        "七月各商品类目的已送达订单数？",
        plan(ORDERS, dimensions=("product_category",)),
        [["UNKNOWN", 1], ["furniture", 1]],
    ),
    ("七月商品销售客单价？", plan(AOV), [[90.90]]),
    ("六月至八月商品销售客单价？", plan(AOV, ALL), [[67.0]]),
    (
        "七月各卖家的商品销售客单价？",
        plan(AOV, dimensions=("seller_id",)),
        [["s1", 50.50], ["s2", 40.40]],
    ),
]


@pytest.fixture
def retriever(query_warehouse, tmp_path):
    index_dir = tmp_path / "search"
    rebuild_index(query_warehouse, ROOT, index_dir)
    return Retriever(index_dir)


@pytest.mark.parametrize(
    ("question", "mock_plan", "expected"), CASES, ids=[p[0] for p in CASES]
)
def test_curated_questions(query_tools, retriever, question, mock_plan, expected):
    planner = Mock(return_value=json.dumps(mock_plan))
    result = query_tools.query_question(question, retriever, planner)
    assert result.status == "success", result
    assert result.rows == expected
    assert result.columns == [*mock_plan["dimensions"], mock_plan["metric_id"]]
    question_arg, documents, repair = planner.call_args.args
    planner.assert_called_once()
    assert question_arg == question
    assert repair is None
    assert any(doc.doc_id == f"metric:{mock_plan['metric_id']}" for doc in documents)
    assert result.retrieved_context_ids == [doc.doc_id for doc in documents]


@pytest.mark.parametrize(
    ("reply", "status", "category"),
    [
        ("{", "error", ErrorCategory.PLAN_PARSE_FAILED),
        (
            json.dumps({"clarification_question": "请提供日期范围。"}),
            "needs_clarification",
            ErrorCategory.SEMANTIC_AMBIGUITY,
        ),
        (json.dumps(plan("fictional_metric")), "error", ErrorCategory.UNKNOWN_METRIC),
    ],
)
def test_failed_questions_remain_structured(
    query_tools, retriever, reply, status, category
):
    planner = Mock(return_value=reply)
    result = query_tools.query_question("查商品销售情况", retriever, planner)
    assert result.status == status
    assert result.error.category == category
    assert result.executed_sql is None
    planner.assert_called_once()


@pytest.mark.parametrize("recovers", [True, False])
def test_repair_has_exactly_one_additional_attempt(
    query_tools, retriever, monkeypatch, recovers
):
    first_failure = QueryIssue(
        ErrorCategory.EXECUTION_FAILED, "fixture bind failure", repairable=True
    )
    actual_execute = QueryTools._query
    attempts = []

    def intercepted(service, raw):
        attempts.append(raw)
        if len(attempts) == 1 or not recovers:
            raise first_failure
        return actual_execute(service, raw)

    monkeypatch.setattr(QueryTools, "_query", intercepted)
    planner = Mock(return_value=json.dumps(plan()))
    result = query_tools.query_question("七月商品销售额是多少？", retriever, planner)
    assert result.status == ("success" if recovers else "error")
    assert len(attempts) == 2
    assert [item.args[2] for item in planner.call_args_list] == [
        None,
        ErrorCategory.EXECUTION_FAILED,
    ]


def test_provider_failure_stops_without_exposing_exception(query_tools, retriever):
    planner = Mock(side_effect=RuntimeError("private fixture marker"))
    result = query_tools.query_question("七月商品销售额是多少？", retriever, planner)
    assert result.error.category == ErrorCategory.PLAN_PARSE_FAILED
    assert "private fixture marker" not in result.model_dump_json()
    planner.assert_called_once()


@pytest.mark.parametrize(
    "category",
    [
        ErrorCategory.CONFIGURATION_ERROR,
        ErrorCategory.AUTHENTICATION_ERROR,
        ErrorCategory.QUOTA_ERROR,
    ],
)
def test_provider_configuration_errors_are_not_repaired(
    query_tools, retriever, category
):
    planner = Mock(
        side_effect=QueryIssue(category, "private fixture marker", repairable=True)
    )
    result = query_tools.query_question("七月商品销售额是多少？", retriever, planner)
    assert result.error.category == category
    assert "private fixture marker" not in result.model_dump_json()
    planner.assert_called_once()
