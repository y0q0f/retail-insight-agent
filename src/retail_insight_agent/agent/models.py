from typing import Annotated, Literal, TypedDict

from pydantic import Field, StringConstraints

from ..query.models import StrictModel, Text, TimeRange

TaskType = Literal[
    "simple_query", "comparison", "attribution", "report", "definition", "clarify"
]
StepId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,40}$")]


class Intent(StrictModel):
    task_type: TaskType
    context_mode: Literal["new", "follow_up", "reset"] = "new"
    metric_id: Text | None = None
    clarification_question: Text | None = None
    time_range: TimeRange | None = Field(
        default=None,
        description="Resolved short-query date range [start, end); omit if inherited or unknown.",
    )
    replace_dimensions: bool = False
    replace_filters: bool = False


class TaskStep(StrictModel):
    step_id: StepId
    tool_name: Text
    arguments: dict[str, object]
    purpose: Text
    depends_on: list[StepId] = Field(default_factory=list, max_length=12)


class TaskPlan(StrictModel):
    task_type: TaskType
    goal: Text
    steps: list[TaskStep] = Field(max_length=12)
    expected_output: Text
    clarification_question: Text | None = None


class EvidenceFocus(StrictModel):
    step_id: StepId | None = None


class AgentLimits(StrictModel):
    max_steps: int = Field(default=6, ge=1, le=12)
    max_tool_calls: int = Field(default=8, ge=1, le=24)
    max_sql_queries: int = Field(default=5, ge=1, le=12)
    timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    max_result_bytes: int = Field(default=1_000_000, ge=2, le=4_000_000)
    max_repairs: int = Field(default=1, ge=0, le=1)


class AgentError(StrictModel):
    category: str
    message: str


class ToolRecord(StrictModel):
    step_id: str
    tool_name: str
    arguments: dict[str, object]
    status: Literal["success", "empty", "error", "needs_clarification"]
    elapsed_ms: float
    result_ref: str | None = None
    error_category: str | None = None


class AgentResponse(StrictModel):
    session_id: str
    request_id: str
    route: str
    status: Literal["success", "empty", "error", "needs_clarification"]
    message: str
    error: AgentError | None = None
    tool_call_records: list[ToolRecord] = Field(default_factory=list)
    results: dict[str, dict] = Field(default_factory=dict)
    business_context: dict | None = None
    retrieved_context_ids: list[str] = Field(default_factory=list)
    focus_step_id: StepId | None = None
    parameter_provenance: dict = Field(default_factory=dict)


class AgentState(TypedDict, total=False):
    session_id: str
    request_id: str
    user_message: None
    conversation_summary: dict | None
    conversation_provenance: dict
    conversation_recent_states: list[str]
    conversation_last_entities: list[dict]
    conversation_analysis: dict | None
    conversation_pending_scope: dict | None
    conversation_pending_candidate: dict | None
    intent: str
    route: str
    metric_id: str | None
    time_range: dict | None
    filters: list[dict]
    dimensions: list[str]
    retrieved_context_ids: list[str]
    query_plan: dict | None
    task_plan: list[dict]
    current_step: int
    tool_calls_used: int
    sql_queries_used: int
    result_bytes: int
    tool_call_records: list[dict]
    step_results: list[str]
    evidence: list[dict]
    error_category: str | None
    retry_count: int
    status: str
    response: str


class AgentIssue(ValueError):
    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category


class UnresolvedQuerySemantics(AgentIssue):
    def __init__(self, message: str):
        super().__init__("semantic_ambiguity", message)
