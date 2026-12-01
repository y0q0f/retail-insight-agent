from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ValidationError

from ..query.models import QueryPlan
from .models import AgentIssue, Intent, TaskPlan


@dataclass(frozen=True)
class PlanningContext:
    message: str
    previous_plan: QueryPlan | None
    knowledge: tuple[dict, ...] = ()
    repair_step: str | None = None
    error_category: str | None = None
    tool_schemas: dict | None = None
    contribution_dimensions: dict[str, list[str]] | None = None
    pending_question: str | None = None
    evidence: tuple[dict, ...] = ()
    approved_query_scope: QueryPlan | None = None
    recent_states: tuple[str, ...] = ()
    last_entities: tuple[dict, ...] = ()
    previous_analysis: dict | None = None
    semantic_draft: bool = False


class AgentPlanner(Protocol):
    def classify(self, context: PlanningContext) -> str: ...
    def build_query_plan(self, context: PlanningContext) -> str: ...
    def build_task_plan(self, context: PlanningContext) -> str: ...


def parse_json[Model: BaseModel](raw: str, schema: type[Model]) -> Model:
    if not isinstance(raw, str) or len(raw) > 24_000:
        raise AgentIssue("invalid_plan", "规划器必须返回有限长度的 JSON 文本。")
    try:
        return schema.model_validate_json(raw)
    except ValidationError as error:
        raise AgentIssue("invalid_plan", "规划器返回了无效的计划。") from error


def short_query_scope(
    intent: Intent, previous: QueryPlan | None, known_metrics: Collection[str]
) -> QueryPlan:
    """Check metric and period before dispatching tools on the model short path."""
    if intent.context_mode != "follow_up":
        previous = None
    metric = intent.metric_id or (previous.metric_id if previous else None)
    dates = intent.time_range or (previous.time_range if previous else None)
    if metric is None and dates is None:
        raise AgentIssue("semantic_ambiguity", "请说明要查询的指标和日期范围。")
    if metric is None:
        raise AgentIssue("semantic_ambiguity", "请说明要查询的业务指标。")
    if metric not in known_metrics:
        raise AgentIssue("unknown_metric", "该指标不在可查询范围。")
    if dates is None:
        raise AgentIssue("semantic_ambiguity", "请补充查询日期，例如年份和月份。")
    if dates.start >= dates.end:
        raise AgentIssue(
            "semantic_ambiguity", "请确认起止日期，开始日期须早于结束日期。"
        )
    return QueryPlan(metric_id=metric, time_range=dates)


def merge_query(
    previous: QueryPlan | None, patch: QueryPlan, intent: Intent
) -> QueryPlan:
    if (
        previous is None
        or intent.context_mode != "follow_up"
        or patch.clarification_question
    ):
        return patch
    changes = patch.model_dump(exclude_unset=True)
    if patch.metric_id and patch.metric_id != previous.metric_id:
        if not {"time_range", "filters", "dimensions"} <= changes.keys():
            raise AgentIssue(
                "semantic_ambiguity", "请确认切换指标后要使用的日期、筛选和分组。"
            )
        return patch
    merged = previous.model_dump()
    if "filters" in changes and patch.filters and not intent.replace_filters:
        replaced = {item.field for item in patch.filters}
        existing = [item for item in merged["filters"] if item["field"] not in replaced]
        changes["filters"] = [*existing, *changes["filters"]]
    if "dimensions" in changes and patch.dimensions and not intent.replace_dimensions:
        changes["dimensions"] = list(
            dict.fromkeys([*previous.dimensions, *patch.dimensions])
        )
    if "dimensions" in changes and "order_by" not in changes:
        allowed = {previous.metric_id, *changes["dimensions"]}
        if any(item.field not in allowed for item in previous.order_by):
            raise AgentIssue(
                "semantic_ambiguity", "分组变更后原排序已不适用，请确认新的排序字段。"
            )
    try:
        return QueryPlan.model_validate(merged | changes)
    except ValidationError as error:
        raise AgentIssue(
            "semantic_ambiguity", "请确认合并后的分组、排序和筛选条件。"
        ) from error


def require_supported_plan(plan: TaskPlan, intent: Intent, max_steps: int) -> None:
    if plan.clarification_question or plan.task_type == "clarify":
        raise AgentIssue(
            "semantic_ambiguity", plan.clarification_question or "请补充任务范围。"
        )
    if plan.task_type != intent.task_type or plan.task_type not in {
        "comparison",
        "attribution",
        "report",
    }:
        raise AgentIssue("unsupported_task", "任务类型与当前查询或分析流程不匹配。")
    if not plan.steps:
        raise AgentIssue("invalid_plan", "任务至少需要一个有效步骤。")
    if len(plan.steps) > max_steps:
        raise AgentIssue("resource_limit", "任务步骤超出上限。")
    visited = set()
    for step in plan.steps:
        dependencies = set(step.depends_on)
        if (
            step.step_id in visited
            or len(dependencies) != len(step.depends_on)
            or not dependencies <= visited
        ):
            raise AgentIssue("invalid_plan", "任务步骤重复，或依赖未在此前完成的步骤。")
        visited.add(step.step_id)
