from decimal import Decimal
from typing import Literal

from pydantic import Field

from ..query.models import (
    DimensionFilter,
    MetricDefinition,
    ParameterSummary,
    StrictModel,
    Text,
    TimeRange,
)

Role = Literal["baseline_total", "current_total", "baseline_groups", "current_groups"]


class AnalysisRequest(StrictModel):
    metric_id: Text
    baseline_time_range: TimeRange
    current_time_range: TimeRange
    filters: list[DimensionFilter] = Field(default_factory=list, max_length=12)
    dimension: Text | None = None
    top_n: int | None = Field(default=None, ge=1, le=500)


class AnalysisTolerance(StrictModel):
    absolute: Decimal = Field(default=Decimal("0.000001"), ge=0, allow_inf_nan=False)
    relative: Decimal = Field(
        default=Decimal("0.000000000001"), ge=0, allow_inf_nan=False
    )
    near_zero: Decimal = Field(default=Decimal("0.000001"), ge=0, allow_inf_nan=False)


class DimensionChange(StrictModel):
    member: str
    baseline: Decimal
    current: Decimal
    delta: Decimal
    contribution_rate: Decimal | None


class Reconciliation(StrictModel):
    passed: bool
    baseline_group_sum: Decimal
    current_group_sum: Decimal
    group_delta_sum: Decimal
    baseline_error: Decimal | None
    current_error: Decimal | None
    delta_error: Decimal | None
    tolerances: AnalysisTolerance
    baseline_tolerance: Decimal | None
    current_tolerance: Decimal | None
    delta_tolerance: Decimal | None


class QueryEvidence(StrictModel):
    role: Role
    query_step_id: str | None
    time_range: TimeRange
    dimensions: list[str]
    sql: str
    parameters: list[ParameterSummary]
    source_views: list[str]
    snapshot_id: str
    elapsed_ms: float
    row_count: int
    status: Literal["success", "empty"]


class AnalysisResult(StrictModel):
    status: Literal["success", "empty"]
    request: AnalysisRequest
    metric: MetricDefinition
    baseline: Decimal | None
    current: Decimal | None
    delta: Decimal | None
    growth_rate: Decimal | None
    groups: list[DimensionChange]
    aligned_group_count: int
    largest_increase: DimensionChange | None
    largest_decrease: DimensionChange | None
    reconciliation: Reconciliation | None
    contribution_status: Literal[
        "not_requested",
        "unsupported",
        "missing_total",
        "reconciliation_failed",
        "near_zero",
        "available",
    ]
    contribution_reason: str | None
    evidence: list[QueryEvidence]
    summary: str


class AnalysisIssue(ValueError):
    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
