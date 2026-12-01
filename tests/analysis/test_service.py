from decimal import Decimal
from pathlib import Path

import pytest

from retail_insight_agent.analysis import AnalysisRequest, analyze_metric_change
from retail_insight_agent.analysis.models import AnalysisIssue
from retail_insight_agent.analysis.service import build_analysis_queries
from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view

ROOT = Path(__file__).resolve().parents[2]
JUNE = {"start": "2018-06-01", "end": "2018-07-01"}
JULY = {"start": "2018-07-01", "end": "2018-08-01"}


@pytest.fixture
def tools(synthetic_olist, tmp_path):
    out = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, out, synthetic=True)
    database = out / DATABASE_NAME
    install_query_view(database)
    return QueryTools(database, ROOT)


def request_for(metric="item_sales_amount", **options):
    values = {"baseline_time_range": JUNE, "current_time_range": JULY} | options
    return AnalysisRequest(metric_id=metric, **values)


def test_sales_analysis_uses_complete_group_queries_and_records_evidence(tools):
    result = analyze_metric_change(
        tools, request_for(dimension="product_category", top_n=1)
    )
    assert (result.baseline, result.current, result.delta) == (
        Decimal("10.10"),
        Decimal("90.90"),
        Decimal("80.80"),
    )
    assert result.growth_rate == 8
    assert result.reconciliation.passed
    assert result.reconciliation.delta_error == 0 and result.aligned_group_count == 2
    assert result.groups[0].member == "UNKNOWN"
    assert len(result.groups) == 1
    assert len(result.evidence) == 4
    assert all(
        item.snapshot_id == tools.snapshot and item.sql and item.source_views
        for item in result.evidence
    )
    assert result.metric.default_filters == {"order_status": "delivered"}


@pytest.mark.parametrize("dimension", ["product_category", "seller_id"])
def test_order_count_does_not_add_overlapping_group_counts(tools, dimension):
    raw_groups = tools.query_data(
        {
            "metric_id": "completed_order_count",
            "time_range": JULY,
            "dimensions": [dimension],
        }
    )
    assert sum(row[1] for row in raw_groups.rows) == 2
    result = analyze_metric_change(
        tools, request_for("completed_order_count", dimension=dimension)
    )
    assert (result.baseline, result.current) == (1, 1)
    assert result.delta == 0 and result.contribution_status == "unsupported"
    assert result.contribution_reason and not result.groups
    assert len(result.evidence) == 2


def test_buyer_state_order_count_is_reconciled_each_period(tools):
    result = analyze_metric_change(
        tools,
        request_for(
            "completed_order_count",
            dimension="customer_state",
            current_time_range={"start": "2018-07-01", "end": "2018-09-01"},
        ),
    )
    assert result.delta == 1 and result.reconciliation.passed
    assert result.groups[0].member == "RJ" and result.groups[0].contribution_rate == 1


@pytest.mark.parametrize(
    "dimension", ["customer_state", "product_category", "seller_id"]
)
def test_aov_compares_ratio_of_original_totals(tools, dimension):
    result = analyze_metric_change(
        tools, request_for("item_sales_aov", dimension=dimension)
    )
    assert result.baseline == Decimal("10.1") and result.current == Decimal("90.9")
    assert result.growth_rate == 8 and result.contribution_status == "unsupported"
    assert result.contribution_reason and len(result.evidence) == 2


def test_empty_sales_does_not_guess_a_total(tools):
    result = analyze_metric_change(
        tools,
        request_for(
            dimension="product_category",
            baseline_time_range={"start": "2019-01-01", "end": "2019-02-01"},
        ),
    )
    assert result.status == "empty" and result.baseline is None
    assert result.delta is None and result.growth_rate is None
    assert not result.reconciliation.passed
    assert result.contribution_status == "missing_total"
    assert all(group.contribution_rate is None for group in result.groups)


def test_empty_orders_return_undefined_growth_and_numeric_delta(tools):
    result = analyze_metric_change(
        tools,
        request_for(
            "completed_order_count",
            baseline_time_range={"start": "2019-01-01", "end": "2019-02-01"},
        ),
    )
    assert result.baseline == 0 and result.delta == 1 and result.growth_rate is None
    assert "基期为零" in result.summary


@pytest.mark.parametrize(
    "overwrite",
    [
        {"snapshot_id": "other"},
        {"columns": ["not_metric"]},
        {"dimensions": ["seller_id"]},
    ],
)
def test_analysis_rejects_mismatched_query_evidence(tools, overwrite):
    request = request_for()
    results = {
        role: tools.query_data(plan)
        for role, plan in build_analysis_queries(tools, request).items()
    }
    results["baseline_total"] = results["baseline_total"].model_copy(update=overwrite)
    with pytest.raises(AnalysisIssue) as caught:
        analyze_metric_change(tools, request, resolved_results=results)
    assert caught.value.category == "invalid_query_evidence"


@pytest.mark.parametrize(
    "dimension", ["customer_state", "product_category", "seller_id"]
)
def test_sales_capability_matrix_from_yaml(tools, dimension):
    assert len(build_analysis_queries(tools, request_for(dimension=dimension))) == 4
