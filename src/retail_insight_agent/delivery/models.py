from typing import Literal

from pydantic import Field

from ..query.models import StrictModel

Cell = str | int | float | bool | None
ReportFormat = Literal["xlsx", "pdf"]


class Table(StrictModel):
    columns: list[str]
    rows: list[list[Cell]]


class Evidence(StrictModel):
    metric_id: str
    definition: str
    unit: str
    time_ranges: list[dict]
    filters: list[dict]
    default_filters: dict[str, str]
    queries: list[dict]
    reconciliation: dict | None = None
    contribution_status: str | None = None
    contribution_reason: str | None = None
    aligned_groups: int | None = None
    displayed_groups: int | None = None


class DataView(StrictModel):
    title: str
    summary: str
    table: Table
    evidence: Evidence
    numeric_columns: list[str] = Field(default_factory=list)
    headline: dict[str, Cell] = Field(default_factory=dict)


class Chart(StrictModel):
    status: Literal["success", "empty"]
    reason: str | None = None
    kind: Literal["bar", "line", "horizontal_bar", "pie"]
    title: str
    unit: str
    x_field: str
    y_field: str
    x: list[str] = Field(default_factory=list)
    y: list[float | None] = Field(default_factory=list)
    values: list[str | None] = Field(default_factory=list)


class ReportDocument(StrictModel):
    main: DataView
    sections: list[DataView] = Field(default_factory=list, max_length=4)
    chart: Chart | None = None


class Artifact(StrictModel):
    artifact_id: str
    filename: str
    format: ReportFormat
    download_url: str


class ReportResult(StrictModel):
    status: Literal["success"] = "success"
    artifact: Artifact


class DeliveryIssue(ValueError):
    def __init__(self, code: str, message: str, *, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after
