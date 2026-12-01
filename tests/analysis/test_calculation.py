from decimal import Decimal

import pytest

from retail_insight_agent.analysis.calculation import (
    compare,
    normalize_groups,
    reconcile_groups,
)
from retail_insight_agent.analysis.models import AnalysisIssue, AnalysisTolerance

D = Decimal


@pytest.mark.parametrize(
    ("baseline", "current", "delta", "growth"),
    [
        ("100", "120", "20", "0.2"),
        ("100", "80", "-20", "-0.2"),
        ("100", "100", "0", "0"),
    ],
)
def test_comparison(baseline, current, delta, growth):
    result = compare(D(baseline), D(current))
    assert result.delta == D(delta)
    assert result.growth_rate == D(growth)


def test_zero_baseline_computes_delta_and_leaves_growth_undefined():
    result = compare(D(0), D(8))
    assert result.delta == D(8)
    assert result.growth_rate is None


@pytest.mark.parametrize("values", [(None, D(2)), (D(2), None), (None, None)])
def test_missing_total_leaves_delta_and_growth_undefined(values):
    result = compare(*values)
    assert result.delta is None
    assert result.growth_rate is None


def test_full_outer_alignment_retains_unknown_and_extreme_shares():
    before = {"existing": D(70), "left": D(20), "UNKNOWN": D(10)}
    after = {"existing": D(65), "new": D(45), "UNKNOWN": D(10)}
    groups, count, increase, decrease, check, status = reconcile_groups(
        D(100),
        D(120),
        before,
        after,
        AnalysisTolerance(),
        None,
    )
    rows = {row.member: row for row in groups}
    assert count == 4 and check.passed and status == "available"
    assert rows["left"].current == 0 and rows["new"].baseline == 0
    assert rows["new"].contribution_rate == D("2.25")
    assert rows["left"].contribution_rate == D("-1")
    assert rows["UNKNOWN"].delta == 0
    assert increase.member == "new" and decrease.member == "left"


def test_equal_total_changes_cannot_hide_period_reconciliation_failures():
    rows, _, _, _, check, status = reconcile_groups(
        D(100),
        D(120),
        {"x": D(90)},
        {"x": D(110)},
        AnalysisTolerance(),
        None,
    )
    assert check.delta_error == D(0)
    assert check.baseline_error == check.current_error == D(10)
    assert not check.passed and status == "reconciliation_failed"
    assert rows[0].delta == D(20) and rows[0].contribution_rate is None


@pytest.mark.parametrize("delta", ["0", "0.0000001"])
def test_flat_or_near_zero_change_suppresses_shares(delta):
    current = D(10) + D(delta)
    rows, _, _, _, check, status = reconcile_groups(
        D(10),
        current,
        {"x": D(10)},
        {"x": current},
        AnalysisTolerance(),
        None,
    )
    assert check.passed and status == "near_zero"
    assert rows[0].contribution_rate is None


def test_top_n_limits_display_after_full_reconciliation():
    rows, count, _, _, check, status = reconcile_groups(
        D(10),
        D(30),
        {"x": D(5), "y": D(5)},
        {"x": D(20), "y": D(10)},
        AnalysisTolerance(),
        1,
    )
    assert count == 2 and len(rows) == 1
    assert check.group_delta_sum == 20 and check.passed and status == "available"
    assert rows[0].contribution_rate == D("0.75")


def test_absolute_and_relative_tolerance():
    _, _, _, _, check, _ = reconcile_groups(
        D(100),
        D(120),
        {"x": D("100.005")},
        {"x": D(120)},
        AnalysisTolerance(absolute=D(0), relative=D("0.0001")),
        None,
    )
    assert not check.passed
    assert check.baseline_error < check.baseline_tolerance
    assert check.delta_error > check.delta_tolerance


def test_null_group_and_existing_unknown_are_aligned():
    assert normalize_groups([[None, 4], ["UNKNOWN", 5], ["known", 1]]) == {
        "UNKNOWN": D(9),
        "known": D(1),
    }


@pytest.mark.parametrize("rows", [[["same", 1], ["same", 2]], [["nan", float("nan")]]])
def test_invalid_group_result_is_rejected(rows):
    with pytest.raises(AnalysisIssue, match="重复|非有限"):
        normalize_groups(rows)


def test_high_precision_amounts_preserve_cents():
    result = compare(
        D("999999999999999999999999999999999999.99"),
        D("1000000000000000000000000000000000000.00"),
    )
    assert result.delta == D("0.01")
