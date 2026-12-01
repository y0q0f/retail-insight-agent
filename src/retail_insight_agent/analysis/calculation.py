from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, localcontext

from .models import AnalysisIssue, AnalysisTolerance, DimensionChange, Reconciliation

ZERO = Decimal(0)


@dataclass(frozen=True)
class Comparison:
    delta: Decimal | None
    growth_rate: Decimal | None


def compare(baseline: Decimal | None, current: Decimal | None) -> Comparison:
    if baseline is None or current is None:
        return Comparison(None, None)
    with localcontext(prec=64, rounding=ROUND_HALF_EVEN):
        delta = current - baseline
        return Comparison(delta, delta / baseline if baseline else None)


def normalize_groups(rows: list[list]) -> dict[str, Decimal]:
    totals = {}
    seen = set()
    with localcontext(prec=64, rounding=ROUND_HALF_EVEN):
        for member, value in rows:
            if member is not None and not isinstance(member, str):
                raise AnalysisIssue(
                    "invalid_query_evidence", "维度成员必须为文本或空值。"
                )
            if member in seen:
                raise AnalysisIssue(
                    "invalid_query_evidence", "查询结果包含重复维度成员。"
                )
            seen.add(member)
            key = member if member not in (None, "") else "UNKNOWN"
            totals[key] = totals.get(key, ZERO) + numeric(value)
    return totals


def numeric(value) -> Decimal:
    if not isinstance(value, (int, float, Decimal)) or isinstance(value, bool):
        raise AnalysisIssue("invalid_query_evidence", "查询结果缺少有效数值。")
    number = Decimal(str(value))
    if not number.is_finite():
        raise AnalysisIssue("invalid_query_evidence", "查询结果含有非有限数值。")
    return number


def reconcile_groups(
    baseline: Decimal | None,
    current: Decimal | None,
    previous: dict[str, Decimal],
    latest: dict[str, Decimal],
    tolerance: AnalysisTolerance,
    top_n: int | None,
) -> tuple[
    list[DimensionChange],
    int,
    DimensionChange | None,
    DimensionChange | None,
    Reconciliation,
    str,
]:
    with localcontext(prec=64, rounding=ROUND_HALF_EVEN):
        aligned = []
        for member in sorted(previous.keys() | latest.keys()):
            before, after = previous.get(member, ZERO), latest.get(member, ZERO)
            aligned.append((member, before, after, after - before))
        before_sum = sum((row[1] for row in aligned), ZERO)
        after_sum = sum((row[2] for row in aligned), ZERO)
        delta_sum = sum((row[3] for row in aligned), ZERO)
        delta = compare(baseline, current).delta

        def check(total, grouped):
            if total is None:
                return None, None
            return abs(grouped - total), max(
                tolerance.absolute, tolerance.relative * max(abs(total), abs(grouped))
            )

        baseline_error, baseline_limit = check(baseline, before_sum)
        current_error, current_limit = check(current, after_sum)
        delta_error, delta_limit = check(delta, delta_sum)
        passed = all(
            error is not None and error <= limit
            for error, limit in (
                (baseline_error, baseline_limit),
                (current_error, current_limit),
                (delta_error, delta_limit),
            )
        )
        if delta is None:
            status = "missing_total"
        elif not passed:
            status = "reconciliation_failed"
        elif abs(delta) <= tolerance.near_zero:
            status = "near_zero"
        else:
            status = "available"

        changes = [
            DimensionChange(
                member=member,
                baseline=before,
                current=after,
                delta=change,
                contribution_rate=change / delta if status == "available" else None,
            )
            for member, before, after, change in aligned
        ]
        increase = next(
            iter(
                sorted(
                    (row for row in changes if row.delta > 0),
                    key=lambda row: (-row.delta, row.member),
                )
            ),
            None,
        )
        decrease = next(
            iter(
                sorted(
                    (row for row in changes if row.delta < 0),
                    key=lambda row: (row.delta, row.member),
                )
            ),
            None,
        )
        ranked = sorted(changes, key=lambda row: (-abs(row.delta), row.member))[:top_n]
        reconciliation = Reconciliation(
            passed=passed,
            baseline_group_sum=before_sum,
            current_group_sum=after_sum,
            group_delta_sum=delta_sum,
            baseline_error=baseline_error,
            current_error=current_error,
            delta_error=delta_error,
            tolerances=tolerance,
            baseline_tolerance=baseline_limit,
            current_tolerance=current_limit,
            delta_tolerance=delta_limit,
        )
        return ranked, len(changes), increase, decrease, reconciliation, status
