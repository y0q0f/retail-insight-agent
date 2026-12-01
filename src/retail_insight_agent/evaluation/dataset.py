import json
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from ..agent.models import Intent, TaskPlan
from ..analysis.models import AnalysisRequest
from ..query.models import QueryPlan, StrictModel

Category = Literal[
    "basic",
    "top_n",
    "multidimensional",
    "multi_turn",
    "comparison",
    "contribution",
    "clarification_error",
]
Stage = Literal["smoke", "quick", "core"]
DATA_VERSION = "olist-phase01-1cd24fcb88b11113"
CORE_DISTRIBUTION = {
    "basic": 8,
    "top_n": 4,
    "multidimensional": 4,
    "multi_turn": 4,
    "comparison": 4,
    "contribution": 4,
    "clarification_error": 2,
}
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,39}$")]
Question = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


class MockReply(StrictModel):
    intent: Intent
    query: dict | None = None
    task: TaskPlan | None = None

    @model_validator(mode="after")
    def match_intent(self):
        kind = self.intent.task_type
        if (self.query is not None) != (kind == "simple_query"):
            raise ValueError("Simple query replies require a QueryPlan patch")
        if self.query is not None:
            QueryPlan.model_validate(self.query)
        if (self.task is not None) != (kind in {"comparison", "attribution", "report"}):
            raise ValueError("Multi-step replies require a TaskPlan")
        return self


class ReferenceEvidence(StrictModel):
    sql: Annotated[str, StringConstraints(min_length=1, max_length=16000)]
    parameters: list[str | int]
    database_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    columns: list[str] = Field(min_length=1)
    numeric_columns: list[str] = Field(min_length=1)
    tolerance: Decimal = Field(ge=0, allow_inf_nan=False)
    rows: list[list[str | int | None]]

    @model_validator(mode="after")
    def check_rows(self):
        if (
            len(set(self.columns)) != len(self.columns)
            or not set(self.numeric_columns) <= set(self.columns)
            or any(len(row) != len(self.columns) for row in self.rows)
        ):
            raise ValueError("Reference rows must match result shape")
        return self


class ExpectedQuery(StrictModel):
    step: Identifier
    plan: QueryPlan
    reference: ReferenceEvidence
    status: Literal["success", "empty"] = "success"

    @model_validator(mode="after")
    def require_scope(self):
        if not self.plan.metric_id or not self.plan.time_range:
            raise ValueError("A reference query requires metric and dates")
        if self.reference.columns != [*self.plan.dimensions, self.plan.metric_id]:
            raise ValueError(
                "Reference columns must match reviewed dimensions and metric"
            )
        return self


class ExpectedAnalysis(StrictModel):
    step: Identifier = "analysis"
    request: AnalysisRequest
    values: dict
    tolerance: Decimal = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def require_value_fields(self):
        if set(self.values) != {
            "baseline",
            "current",
            "delta",
            "growth_rate",
            "contribution_status",
            "aligned_group_count",
            "groups",
            "reconciliation",
        }:
            raise ValueError("Incomplete analysis reference")
        required_group = {"member", "baseline", "current", "delta", "contribution_rate"}
        if any(set(group) != required_group for group in self.values["groups"]):
            raise ValueError("Incomplete contribution group")
        required_reconciliation = {
            "passed",
            "baseline_group_sum",
            "current_group_sum",
            "group_delta_sum",
            "baseline_error",
            "current_error",
            "delta_error",
        }
        reconciliation = self.values["reconciliation"]
        if (
            reconciliation is not None
            and set(reconciliation) != required_reconciliation
        ):
            raise ValueError("Incomplete reconciliation")
        return self


class ExpectedReport(StrictModel):
    step: Identifier
    format: Literal["xlsx", "pdf"]


class ExpectedChart(StrictModel):
    step: Identifier
    x_field: str
    y_field: str
    kind: Literal["bar", "line"]


class ExpectedTurn(StrictModel):
    intent: str
    context_mode: Literal["new", "follow_up", "reset"] = "new"
    route: Literal["short", "multi", "definition", "clarify", "reset", "unsupported"]
    status: Literal["success", "empty", "error", "needs_clarification"]
    error: str | None = None
    tools: list[str]
    business_sql_calls: int = Field(ge=0)
    task_steps: list[list[str]] = Field(default_factory=list)
    arguments: dict[str, dict] = Field(default_factory=dict)
    queries: list[ExpectedQuery] = Field(default_factory=list)
    analysis: ExpectedAnalysis | None = None
    chart: ExpectedChart | None = None
    reports: list[ExpectedReport] = Field(default_factory=list)
    relevant_docs: list[str] = Field(default_factory=list)
    rejected_dimension: str | None = None

    @model_validator(mode="after")
    def require_query_references(self):
        if self.business_sql_calls != len(self.queries):
            raise ValueError("Every expected SQL call needs frozen reference rows")
        return self


class Inheritance(StrictModel):
    keep: list[str]
    change: list[str]


class EvalTurn(StrictModel):
    question: Question
    session: Identifier = "primary"
    inheritance: Inheritance | None = None
    mock: MockReply
    expected: ExpectedTurn


class EvalCase(StrictModel):
    case_id: Identifier
    category: Category
    data_version: Literal["olist-phase01-1cd24fcb88b11113"]
    split: Literal["dev", "holdout"]
    smoke: bool = False
    turns: list[EvalTurn] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def validate_smoke(self):
        if self.smoke and self.split != "dev":
            raise ValueError("Smoke cases must belong to the development split")
        return self


def load_cases(path: Path, stage: Stage) -> list[EvalCase]:
    cases = []
    seen = set()
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            try:
                raw = json.loads(line)
                if raw["case_id"] in seen:
                    raise ValueError("Duplicate case ID")
                seen.add(raw["case_id"])
                if stage != "core" and raw["split"] != "dev":
                    continue
                if stage == "smoke" and not raw.get("smoke"):
                    continue
                cases.append(EvalCase.model_validate_json(line))
            except (ValueError, KeyError, TypeError) as issue:
                raise ValueError(
                    f"{path.name} line {line_no}: invalid evaluation case"
                ) from issue
    return cases
