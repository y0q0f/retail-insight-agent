from typing import Literal

from pydantic import Field

from ..delivery.models import Artifact, Chart, DataView, Evidence, ReportFormat, Table
from ..query.models import StrictModel


class ChatInput(StrictModel):
    session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    message: str = Field(min_length=1, max_length=2000)


class SessionCreated(StrictModel):
    session_id: str
    session_token: str


class ErrorInfo(StrictModel):
    code: str
    message: str


class Progress(StrictModel):
    step: str
    status: Literal["running", "success", "empty", "error", "needs_clarification"]
    elapsed_ms: float | None = None


class ChatResponse(StrictModel):
    request_id: str
    status: Literal["completed", "needs_clarification", "running", "failed"]
    answer: str = ""
    summary: str = ""
    table: Table | None = None
    chart: Chart | None = None
    evidence: Evidence | None = None
    sections: list[DataView] = Field(default_factory=list)
    task_progress: list[Progress] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
    error: ErrorInfo | None = None


class HistoryItem(StrictModel):
    message: str
    response: ChatResponse


class ReportInput(StrictModel):
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    format: ReportFormat


class SessionRenameInput(StrictModel):
    title: str = Field(min_length=1, max_length=80)


class SessionSummary(StrictModel):
    session_id: str
    session_token: str
    title: str
