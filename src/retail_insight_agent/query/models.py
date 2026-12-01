import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
]


def _date(value: object) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    raise ValueError("Expected a calendar date in YYYY-MM-DD format")


CalendarDate = Annotated[date, BeforeValidator(_date)]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class TimeRange(StrictModel):
    start: CalendarDate
    end: CalendarDate


class DimensionFilter(StrictModel):
    field: Text
    operator: Text
    value: Text | Annotated[list[Text], Field(min_length=1, max_length=50)]


class SortOrder(StrictModel):
    field: Text
    direction: Literal["asc", "desc"]


class QueryPlan(StrictModel):
    metric_id: Text | None = None
    dimensions: list[Text] = Field(default_factory=list, max_length=3)
    time_range: TimeRange | None = None
    filters: list[DimensionFilter] = Field(default_factory=list, max_length=12)
    order_by: list[SortOrder] = Field(default_factory=list, max_length=4)
    limit: int | None = None
    min_metric_exclusive: Annotated[float, Field(ge=0, le=1e12)] | None = None
    share_top_n: Annotated[int, Field(ge=1, le=50)] | None = None
    clarification_question: Text | None = None


class QueryLimits(StrictModel):
    max_rows: int = Field(default=500, ge=1, le=10_000)
    max_result_bytes: int = Field(default=1_000_000, ge=2, le=16_000_000)
    timeout_seconds: float = Field(default=3.0, gt=0, le=30)


class ErrorCategory(StrEnum):
    PLAN_PARSE_FAILED = "plan_parse_failed"
    UNKNOWN_METRIC = "unknown_metric"
    UNKNOWN_DIMENSION = "unknown_dimension"
    INVALID_FILTER = "invalid_filter"
    SEMANTIC_AMBIGUITY = "semantic_ambiguity"
    SQL_VALIDATION_FAILED = "sql_validation_failed"
    EXECUTION_FAILED = "execution_failed"
    TIMEOUT = "timeout"
    EMPTY_RESULT = "empty_result"
    RESOURCE_LIMIT = "resource_limit"
    CONFIGURATION_ERROR = "configuration_error"
    AUTHENTICATION_ERROR = "authentication_error"
    QUOTA_ERROR = "quota_error"


class QueryIssue(ValueError):
    def __init__(
        self, category: ErrorCategory, message: str, *, repairable: bool = False
    ):
        super().__init__(message)
        self.category = category
        self.repairable = repairable


class ToolError(StrictModel):
    category: ErrorCategory
    message: str
    retryable: bool = False


class MetricDefinitionInput(StrictModel):
    metric_id: Text


class MetricDefinition(StrictModel):
    metric_id: str
    display_name: str
    definition: str
    unit: str
    default_filters: dict[str, str]
    allowed_dimensions: list[str]
    caveats: list[str]
    source_paths: list[str]
    version: int


class MetricDefinitionResult(StrictModel):
    status: Literal["success", "error"]
    definition: MetricDefinition | None = None
    error: ToolError | None = None


class ParameterSummary(StrictModel):
    field: str
    value_type: Literal["date", "text", "number"]


class QueryResult(StrictModel):
    status: Literal["success", "empty", "needs_clarification", "error"]
    columns: list[str] = Field(default_factory=list)
    rows: list[list[str | int | float | Decimal | None]] = Field(default_factory=list)
    row_count: int = 0
    metric_id: str | None = None
    definition: str | None = None
    unit: str | None = None
    time_range: TimeRange | None = None
    filters: list[DimensionFilter] = Field(default_factory=list)
    default_filters: dict[str, str] = Field(default_factory=dict)
    dimensions: list[str] = Field(default_factory=list)
    min_metric_exclusive: float | None = None
    share_top_n: int | None = None
    executed_sql: str | None = None
    parameters: list[ParameterSummary] = Field(default_factory=list)
    source_views: list[str] = Field(default_factory=list)
    elapsed_ms: float | None = None
    snapshot_id: str | None = None
    retrieved_context_ids: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    error: ToolError | None = None
