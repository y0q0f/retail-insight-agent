import inspect
import re
from time import monotonic

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from ..analysis import AnalysisResult
from ..query import QueryPlan, QueryResult
from ..query.entities import EntityDictionary
from ..query.language import (
    DATE,
    ISO_DATE,
    ITEM_BREAKDOWN,
    ITEM_GRAIN_HINT,
    named_periods,
    normalize,
    unsupported_hint,
)
from ..query.models import QueryIssue
from .dialogue import PendingScope, fill_period, pending_scope, period_reply
from .models import (
    AgentIssue,
    AgentLimits,
    AgentState,
    EvidenceFocus,
    Intent,
    TaskPlan,
    ToolRecord,
    UnresolvedQuerySemantics,
)
from .planning import (
    AgentPlanner,
    PlanningContext,
    merge_query,
    parse_json,
    require_supported_plan,
)
from .provenance import (
    FOLLOW,
    YEAR_REPLY,
    ground_comparison_dates,
    ground_short_query,
    optional_analysis_limit,
    verify_query_semantics,
    verify_semantic_draft,
)
from .runtime import CallGate, Turn
from .semantic_candidate import CONFIRM, confirmed_provenance, describe_candidate
from .tools import (
    ANALYZE,
    CHART,
    DEFINITION,
    QUERY,
    REPORT,
    RETRIEVE,
    AnalysisArguments,
    KnowledgeResult,
    ToolRegistry,
    argument_summary,
)

REPAIRABLE_ERRORS = {"execution_failed"}
PLANNER_STOP_ERRORS = {
    "configuration_error",
    "authentication_error",
    "quota_error",
    "timeout",
    "resource_limit",
    "concurrency_limit",
    "coordinator_unavailable",
}


def failure(issue: AgentIssue) -> AgentState:
    clarify = issue.category == "semantic_ambiguity"
    return {
        "status": "needs_clarification" if clarify else "error",
        "error_category": issue.category,
        "response": "请补充或确认查询条件。" if clarify else str(issue),
    }


def business_fields(plan: QueryPlan | None) -> AgentState:
    values = (
        plan.model_dump(mode="json", exclude={"clarification_question"}) if plan else {}
    )
    return {
        "metric_id": values.get("metric_id"),
        "time_range": values.get("time_range"),
        "filters": values.get("filters", []),
        "dimensions": values.get("dimensions", []),
        "query_plan": values or None,
    }


class Workflow:
    def __init__(
        self,
        tools: ToolRegistry,
        planner: AgentPlanner,
        limits: AgentLimits,
        *,
        local_concurrency: int = 1,
        distributed_semaphore=None,
    ):
        self.tools = tools
        self.planner = planner
        self.limits = limits
        self.gate = CallGate(
            local_concurrency=local_concurrency,
            distributed_semaphore=distributed_semaphore,
        )
        self.interactive = getattr(planner, "interactive_scope", False) is True
        self.local_dialogue = getattr(planner, "dialogue_scope", False) is True
        self.semantic_confirmation = (
            getattr(planner, "semantic_confirmation", False) is True
        )
        self.entities = (
            EntityDictionary(tools.query_tools.database)
            if getattr(planner, "requires_query_scope", False) is True
            else None
        )

    def _plan(
        self, turn, method, schema, *, previous=None, repair_step=None, evidence=()
    ):
        model_cap = getattr(self.planner, "max_model_calls", None)
        if type(model_cap) is int:
            if turn.model_calls >= model_cap:
                raise AgentIssue("resource_limit", "本轮模型调用已达到上限。")
            turn.model_calls += 1
        label = (
            {
                Intent: "classify_task",
                TaskPlan: "build_task_plan",
                QueryPlan: "build_query_plan",
                EvidenceFocus: "review_evidence",
            }[schema]
            if not repair_step
            else "repair_query"
        )
        started = monotonic()
        turn.notify(label, "running")
        context = PlanningContext(
            turn.message,
            previous,
            turn.knowledge,
            repair_step,
            "execution_failed" if repair_step else None,
            {
                name: model.model_json_schema()
                for name, model in self.tools.input_models.items()
            }
            if schema is TaskPlan
            else None,
            {
                metric_id: metric.contribution_dimensions.copy()
                for metric_id, (metric, _) in self.tools.query_tools.metrics.items()
            }
            if schema is TaskPlan
            else None,
            pending_question=turn.pending_question
            if schema is not EvidenceFocus
            else None,
            evidence=evidence,
            approved_query_scope=turn.approved_query_scope
            if schema is QueryPlan or (schema is Intent and self.local_dialogue)
            else None,
            recent_states=turn.recent_states,
            last_entities=turn.last_entities,
            previous_analysis=turn.previous_analysis,
            semantic_draft=turn.semantic_draft,
        )
        try:
            raw = self.gate.call(turn.deadline, lambda: method(context))
            result = parse_json(raw, schema)
        except AgentIssue:
            turn.notify(label, "error", round((monotonic() - started) * 1000, 3))
            raise
        except QueryIssue as issue:
            category = issue.category.value
            if category in PLANNER_STOP_ERRORS:
                raise AgentIssue(category, "规划器当前不可用。") from issue
            raise AgentIssue("planner_error", "规划器调用失败。") from issue
        except Exception as error:
            raise AgentIssue("planner_error", "规划器调用失败。") from error
        turn.notify(label, "success", round((monotonic() - started) * 1000, 3))
        return result

    def parse_request(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        summary = state.get("conversation_summary")
        updates: AgentState = {
            "intent": "clarify",
            "route": "clarify",
            "status": "running",
            "task_plan": [],
            "current_step": 0,
            "tool_calls_used": 0,
            "sql_queries_used": 0,
            "result_bytes": 0,
            "tool_call_records": [],
            "step_results": [],
            "evidence": [],
            "error_category": None,
            "retry_count": 0,
            "retrieved_context_ids": [],
            "response": "",
            **business_fields(None),
        }
        turn.previous = QueryPlan.model_validate(summary) if summary else None
        turn.recent_states = tuple(state.get("conversation_recent_states", ()))
        turn.last_entities = tuple(state.get("conversation_last_entities", ()))
        turn.previous_analysis = state.get("conversation_analysis")
        turn.previous_provenance = state.get("conversation_provenance") or {}
        if (
            self.semantic_confirmation
            and normalize(turn.message).strip("。?!") == CONFIRM
            and (stored_candidate := state.get("conversation_pending_candidate"))
        ):
            turn.confirmed_candidate = QueryPlan.model_validate(stored_candidate)
        if self.local_dialogue:
            reply = period_reply(turn.message)
            stored = state.get("conversation_pending_scope")
            if reply and stored:
                turn.pending_scope = PendingScope.model_validate(stored)
                turn.approved_query_scope = fill_period(turn.pending_scope, reply)
                if turn.approved_query_scope is None:
                    turn.pending_scope.period_fragment = reply
            elif reply and turn.previous and DATE.fullmatch(reply):
                turn.message = f"换成{reply}"
            else:
                turn.pending_scope = pending_scope(
                    turn.message, self.tools.query_tools, turn.request_id
                )
        return updates

    def classify_task(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        try:
            if (
                self.semantic_confirmation
                and normalize(turn.message).strip("。?!") == CONFIRM
            ):
                turn.intent = (
                    Intent(task_type="simple_query")
                    if turn.confirmed_candidate
                    else Intent(
                        task_type="clarify",
                        clarification_question="本会话当前没有待确认的查询。",
                    )
                )
            elif (
                turn.pending_scope
                and period_reply(turn.message)
                and not turn.approved_query_scope
            ):
                turn.intent = Intent(
                    task_type="clarify", clarification_question="请问是哪一年的数据？"
                )
            elif turn.message.strip(" \t\n。！!.") == "重新开始":
                turn.intent = Intent(task_type="clarify", context_mode="reset")
            else:
                turn.intent = self._plan(
                    turn,
                    self.planner.classify,
                    Intent,
                    previous=turn.previous,
                )
            return {"intent": turn.intent.task_type}
        except AgentIssue as issue:
            return failure(issue)

    def merge_context(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        intent = turn.intent
        if intent is None:
            return failure(AgentIssue("invalid_plan", "缺少任务类型。"))
        if turn.confirmed_candidate:
            return {"intent": "simple_query", "route": "short"}
        if intent.context_mode == "reset" and (
            not self.interactive or turn.message.strip(" \t\n。！!.") == "重新开始"
        ):
            turn.previous = None
            return {
                "route": "reset",
                "conversation_summary": None,
                "conversation_provenance": {},
                "conversation_recent_states": [],
                "conversation_last_entities": [],
                "conversation_analysis": None,
                "conversation_pending_scope": None,
                "conversation_pending_candidate": None,
                "status": "success",
                "response": "已清空当前会话的查询条件。",
            }
        if self.interactive:
            try:
                intent = self._interactive_intent(turn, intent)
                turn.intent = intent
            except AgentIssue as issue:
                self._record_scope_failure(turn, issue)
                return failure(issue)
        if intent.task_type == "clarify" or intent.clarification_question:
            turn.clarification = (
                intent.clarification_question or "请补充查询指标和范围。"
            )
            return failure(
                AgentIssue(
                    "semantic_ambiguity",
                    intent.clarification_question or "请补充查询指标和范围。",
                )
            )
        if intent.task_type == "report" and REPORT not in self.tools.input_models:
            return {"route": "unsupported"} | failure(
                AgentIssue("unsupported_task", "该任务所需的工具尚未启用。")
            )
        if (
            intent.context_mode == "follow_up"
            and turn.previous is None
            and not (self.interactive and turn.pending_question)
        ):
            turn.clarification = "当前没有可继承的查询范围，请补充指标和日期。"
            return failure(
                AgentIssue(
                    "semantic_ambiguity", "当前没有可继承的查询范围，请补充指标和日期。"
                )
            )
        if intent.context_mode != "follow_up":
            turn.previous = None
        if intent.task_type == "simple_query" and self.entities is not None:
            try:
                grounded = ground_short_query(
                    intent,
                    turn,
                    self.tools.query_tools,
                    self.entities,
                    interactive=self.interactive,
                )
                turn.approved_query_scope = grounded.plan
                turn.provenance = grounded.provenance
            except AgentIssue as issue:
                if (
                    isinstance(issue, UnresolvedQuerySemantics)
                    and self.semantic_confirmation
                    and intent.context_mode == "new"
                    and intent.metric_id in self.tools.query_tools.metrics
                    and not period_reply(turn.message)
                ):
                    turn.semantic_draft = True
                else:
                    self._record_scope_failure(turn, issue)
                    return failure(issue)
        return {
            "intent": intent.task_type,
            "route": {
                "simple_query": "short",
                "comparison": "multi",
                "attribution": "multi",
                "report": "multi",
                "definition": "definition",
            }[intent.task_type],
        }

    def _interactive_intent(self, turn, intent):
        text = normalize(turn.message)
        if intent.context_mode == "reset":
            raise AgentIssue("semantic_ambiguity", "请说明本轮需要查询的指标和范围。")
        if hint := unsupported_hint(text):
            raise AgentIssue("semantic_ambiguity", hint)
        if ITEM_BREAKDOWN.search(text):
            raise AgentIssue("semantic_ambiguity", ITEM_GRAIN_HINT)
        try:
            delivery_follow = bool(
                turn.previous and re.search(r"刚才|上一轮|上一张", text)
            )
            compose = self.planner.compose_task
            if "previous_analysis" in inspect.signature(compose).parameters:
                task = compose(
                    turn.message,
                    turn.previous,
                    previous_analysis=turn.previous_analysis,
                )
            else:
                task = compose(
                    turn.message, turn.previous if delivery_follow else None
                )
        except (ValueError, OverflowError) as error:
            hint = str(error)
            raise AgentIssue(
                "semantic_ambiguity",
                hint
                if re.search(r"[\u3400-\u9fff]", hint)
                else "请确认任务的日期、筛选和范围。",
            ) from error
        if task is not None:
            turn.task = task
            turn.composed_task = True
            return Intent(
                task_type=task.task_type,
                context_mode="follow_up" if delivery_follow else "new",
            )
        if intent.task_type == "definition":
            return intent
        has_date = DATE.search(text) or ISO_DATE.search(text) or named_periods(text)
        year_reply = YEAR_REPLY.fullmatch(text)
        if year_reply and turn.pending_question:
            # A year can complete an unresolved month without a previous QueryPlan.
            return Intent(task_type="simple_query")
        reply = period_reply(text)
        if reply and turn.pending_question:
            scope = pending_scope(turn.pending_question, self.tools.query_tools, None)
            if scope and fill_period(scope, reply) is not None:
                if intent.task_type == "simple_query":
                    return intent.model_copy(update={"context_mode": "new"})
                return Intent(task_type="simple_query")
        if (
            turn.previous
            and (year_reply or reply or FOLLOW.search(text))
            and not (has_date and "新问题" in text)
        ):
            return Intent(task_type="simple_query", context_mode="follow_up")
        month = DATE.search(text)
        if month and not month["year"] and not ISO_DATE.search(text):
            raise AgentIssue("semantic_ambiguity", "请问要查询哪一年的数据？")
        return intent

    @staticmethod
    def _record_scope_failure(turn, issue):
        turn.provenance["validation"] = {
            "source": "model_inferred" if turn.intent.time_range else "unknown",
            "proposed_time_range": turn.intent.time_range.model_dump(mode="json")
            if turn.intent.time_range
            else None,
            "source_request_id": turn.request_id,
            "verified": False,
            "reason": str(issue),
            "category": issue.category,
        }
        if issue.category == "semantic_ambiguity":
            turn.clarification = str(issue)

    def verify_task_queries(self, turn, steps):
        if self.entities is None:
            return
        analysis = [step.arguments for step in steps if step.tool_name == ANALYZE]
        if turn.composed_task and (turn.previous or turn.previous_analysis):
            return
        periods = ground_comparison_dates(turn.message) if analysis else None
        for args in analysis:
            if [args.baseline_time_range, args.current_time_range] != periods:
                raise AgentIssue(
                    "invalid_plan", "分析的两期方向与已核验的用户范围不一致。"
                )
            if args.top_n != optional_analysis_limit(turn.message):
                raise AgentIssue("semantic_order", "贡献明细数量与用户要求不一致。")
        queries = [step for step in steps if step.tool_name == QUERY]
        for step in queries:
            candidate = step.arguments
            if periods and candidate.time_range not in periods:
                raise AgentIssue("invalid_plan", "计划引用了未指定的分析期间。")
            grounded = ground_short_query(
                Intent(task_type="simple_query", context_mode=turn.intent.context_mode),
                turn,
                self.tools.query_tools,
                self.entities,
                period=candidate.time_range if periods else None,
                analytical=bool(analysis),
                interactive=self.interactive,
            )
            turn.provenance[step.step_id] = grounded.provenance
            verify_query_semantics(grounded.plan, candidate, allow_total=bool(analysis))
            if any(
                args.dimension is not None
                and [args.dimension] != grounded.plan.dimensions
                for args in analysis
            ):
                raise AgentIssue("semantic_grain", "贡献维度与用户要求不一致。")

    def _check_budget(self, state: AgentState, calls: int, queries: int) -> None:
        if (
            state["tool_calls_used"] + calls > self.limits.max_tool_calls
            or state["sql_queries_used"] + queries > self.limits.max_sql_queries
        ):
            raise AgentIssue("resource_limit", "计划超出工具或 SQL 查询调用预算。")

    def _invoke(
        self, state: AgentState, turn: Turn, step, *, retain: bool
    ) -> AgentState:
        turn.latest = None
        try:
            self._check_budget(state, 1, int(step.tool_name == QUERY))
            if monotonic() >= turn.deadline:
                raise AgentIssue("timeout", "任务已达到总时限。")
        except AgentIssue as issue:
            return failure(issue)

        sequence = state["tool_calls_used"] + 1
        progress_id = f"{step.tool_name}:{sequence}"
        turn.notify(progress_id, "running")
        started = monotonic()
        reference = None
        error_category = None
        bytes_used = state["result_bytes"]
        updates: AgentState = {}
        try:
            result = self.gate.call(
                turn.deadline,
                lambda: self.tools.run(
                    step, turn.data_results, session_id=state["session_id"]
                ),
            )
            status = result.status
            problem = getattr(result, "error", None)
            error_category = problem.category.value if problem else None
            size = len(result.model_dump_json().encode())
            if bytes_used + size > self.limits.max_result_bytes:
                raise AgentIssue("resource_limit", "任务累计工具结果超过大小上限。")
            bytes_used += size
            if monotonic() >= turn.deadline:
                raise AgentIssue("timeout", "任务已达到总时限。")
            turn.latest = result
            if retain and status in {"success", "empty"}:
                reference = f"{state['request_id']}:{sequence}"
                turn.results[reference] = result.model_dump(mode="json")
        except AgentIssue as issue:
            status = "error"
            error_category = issue.category
            updates = failure(issue)
        except Exception:  # noqa: BLE001 - isolate registered tool exceptions
            status = "error"
            error_category = "tool_exception"
            updates = failure(AgentIssue(error_category, "工具调用失败。"))
        record = ToolRecord(
            step_id=step.step_id,
            tool_name=step.tool_name,
            arguments=argument_summary(step),
            status=status,
            elapsed_ms=round((monotonic() - started) * 1000, 3),
            result_ref=reference,
            error_category=error_category,
        )
        turn.notify(progress_id, status, record.elapsed_ms)
        return updates | {
            "tool_calls_used": sequence,
            "sql_queries_used": state["sql_queries_used"]
            + int(step.tool_name == QUERY),
            "tool_call_records": [
                *state["tool_call_records"],
                record.model_dump(mode="json"),
            ],
            "result_bytes": bytes_used,
        }

    def retrieve_context(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        step = self.tools.prepare(
            "context",
            RETRIEVE,
            {"question": turn.message, "include_metric_candidates": True},
        )
        updates = self._invoke(state, turn, step, retain=False)
        if isinstance(turn.latest, KnowledgeResult):
            turn.knowledge = tuple(
                document.model_dump(mode="json") for document in turn.latest.documents
            )
            updates["retrieved_context_ids"] = [
                document["doc_id"] for document in turn.knowledge
            ]
        return updates

    def build_query_plan(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        try:
            if turn.confirmed_candidate:
                turn.plan = turn.confirmed_candidate
                turn.provenance = confirmed_provenance(turn.plan, turn)
                return {}
            patch = self._plan(
                turn, self.planner.build_query_plan, QueryPlan, previous=turn.previous
            )
            if turn.semantic_draft:
                if patch.clarification_question:
                    raise AgentIssue("semantic_ambiguity", patch.clarification_question)
                self.tools.prepare("candidate", QUERY, patch)
                verify_semantic_draft(
                    turn.intent,
                    turn,
                    patch,
                    self.tools.query_tools.metrics,
                    self.entities,
                )
                turn.pending_candidate = patch
                turn.clarification = describe_candidate(
                    patch, self.tools.query_tools.metrics
                )
                return failure(AgentIssue("semantic_ambiguity", turn.clarification))
            if self.interactive and turn.approved_query_scope is not None:
                approved = turn.approved_query_scope
                turn.plan = QueryPlan.model_validate(
                    approved.model_dump() | patch.model_dump(exclude_unset=True)
                )
                if not turn.plan.clarification_question:
                    verify_query_semantics(approved, turn.plan)
                return {}
            merge_intent = turn.intent
            if turn.approved_query_scope is not None:
                merge_intent = turn.intent.model_copy(
                    update={
                        "replace_dimensions": True,
                        "replace_filters": True,
                    }
                )
            turn.plan = merge_query(turn.previous, patch, merge_intent)
            if (
                turn.approved_query_scope is not None
                and not turn.plan.clarification_question
            ):
                verify_query_semantics(turn.approved_query_scope, turn.plan)
        except AgentIssue as issue:
            if self.entities is not None:
                self._record_scope_failure(turn, issue)
            elif issue.category == "semantic_ambiguity":
                turn.clarification = str(issue)
            return failure(issue)
        return {}

    def validate_plan(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        try:
            self._check_budget(state, 1, 1)
            step = self.tools.prepare("query", QUERY, turn.plan)
        except AgentIssue as issue:
            if issue.category == "semantic_ambiguity":
                turn.clarification = str(issue)
            return failure(issue)
        turn.steps = [step]
        return business_fields(turn.plan)

    def prepare_definition(
        self, state: AgentState, runtime: Runtime[Turn]
    ) -> AgentState:
        turn = runtime.context
        metric_id = turn.intent.metric_id
        if metric_id is None:
            turn.clarification = "请指定要了解的指标。"
            return failure(AgentIssue("semantic_ambiguity", "请指定要了解的指标。"))
        try:
            self._check_budget(state, 1, 0)
            turn.steps = [
                self.tools.prepare("definition", DEFINITION, {"metric_id": metric_id})
            ]
        except AgentIssue as issue:
            return failure(issue)
        return {"metric_id": metric_id}

    def build_task_plan(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        if turn.composed_task:
            return {}
        try:
            turn.task = self._plan(
                turn, self.planner.build_task_plan, TaskPlan, previous=turn.previous
            )
        except AgentIssue as issue:
            return failure(issue)
        return {}

    def validate_task_plan(
        self, state: AgentState, runtime: Runtime[Turn]
    ) -> AgentState:
        turn = runtime.context
        plan = turn.task
        try:
            require_supported_plan(plan, turn.intent, self.limits.max_steps)
            self._check_budget(
                state,
                len(plan.steps),
                sum(step.tool_name == QUERY for step in plan.steps),
            )
            steps = [
                self.tools.prepare(step.step_id, step.tool_name, step.arguments)
                for step in plan.steps
            ]
            earlier = {}
            for contract, step in zip(plan.steps, steps, strict=True):
                self.tools.validate_references(step, contract.depends_on, earlier)
                earlier[step.step_id] = step
            analysis_steps = [step for step in steps if step.tool_name == ANALYZE]
            if plan.task_type == "report" and not any(
                step.tool_name in {CHART, REPORT} for step in steps
            ):
                raise AgentIssue("invalid_plan", "交付任务需要已注册的图表或导出步骤。")
            if plan.task_type == "attribution" and not any(
                step.arguments.dimension for step in analysis_steps
            ):
                raise AgentIssue("invalid_plan", "贡献拆解需要一个明确维度和分析步骤。")
            queries = {
                step.arguments.model_dump_json()
                for step in steps
                if step.tool_name == QUERY
            }
            if (
                plan.task_type == "comparison"
                and not analysis_steps
                and len(queries) < 2
            ):
                raise AgentIssue(
                    "invalid_plan", "多次查询需要至少两个不同的有效查询计划。"
                )
            self.verify_task_queries(turn, steps)
            turn.steps = steps
        except AgentIssue as issue:
            if issue.category == "semantic_ambiguity":
                turn.clarification = str(issue)
            return failure(issue)
        return {
            "task_plan": [
                {"step_id": step.step_id, "tool_name": step.tool_name} for step in steps
            ]
        }

    def execute_next_tool(
        self, state: AgentState, runtime: Runtime[Turn]
    ) -> AgentState:
        turn = runtime.context
        return self._invoke(state, turn, turn.steps[state["current_step"]], retain=True)

    def validate_tool_result(
        self, state: AgentState, runtime: Runtime[Turn]
    ) -> AgentState:
        if state["status"] != "running":
            return {}
        turn = runtime.context
        result = turn.latest
        if result.status in {"error", "needs_clarification"}:
            error = result.error
            failed_step = turn.steps[state["current_step"]]
            if (
                failed_step.tool_name == QUERY
                and error.retryable
                and error.category.value in REPAIRABLE_ERRORS
                and state["retry_count"] < self.limits.max_repairs
            ):
                try:
                    self._check_budget(state, 1, 1)
                except AgentIssue as issue:
                    return failure(issue)
                return {"status": "repair", "retry_count": state["retry_count"] + 1}
            message = (
                result.clarification_question or "请补充查询条件。"
                if result.status == "needs_clarification"
                else "工具执行未完成。"
            )
            if result.status == "needs_clarification":
                turn.clarification = message
            return failure(AgentIssue(error.category.value, message))

        record = state["tool_call_records"][-1]
        reference = record["result_ref"]
        evidence = {
            "step_id": record["step_id"],
            "tool_name": record["tool_name"],
            "result_ref": reference,
        }
        if isinstance(result, KnowledgeResult):
            evidence["doc_ids"] = [document.doc_id for document in result.documents]
        if isinstance(result, (QueryResult, AnalysisResult)):
            turn.data_results[record["step_id"]] = result
        if isinstance(result, AnalysisResult):
            turn.analysis_summary = result.summary
            turn.analysis_empty = result.status == "empty"
        if result.status == "empty":
            turn.empty_steps += 1
        else:
            turn.successful_steps += 1
        return {
            "current_step": state["current_step"] + 1,
            "step_results": [*state["step_results"], reference],
            "evidence": [*state["evidence"], evidence],
        }

    def repair_query(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        index = state["current_step"]
        step = turn.steps[index]
        previous = step.arguments
        try:
            patch = self._plan(
                turn,
                self.planner.build_query_plan,
                QueryPlan,
                previous=previous,
                repair_step=step.step_id,
            )
            plan = merge_query(
                previous,
                patch,
                Intent(task_type="simple_query", context_mode="follow_up"),
            )
            fields = ("metric_id", "time_range", "dimensions", "filters")
            if any(getattr(previous, name) != getattr(plan, name) for name in fields):
                raise AgentIssue("invalid_plan", "修复步骤不能改变已确认的查询范围。")
            if self.entities is not None:
                verify_query_semantics(previous, plan)
            if plan.limit != previous.limit and any(
                isinstance(other.arguments, AnalysisArguments)
                and step.step_id in other.arguments.query_refs.model_dump().values()
                for other in turn.steps
            ):
                raise AgentIssue(
                    "invalid_plan", "修复不能截断分析所引用的完整查询结果。"
                )
            turn.steps[index] = self.tools.prepare(step.step_id, QUERY, plan)
        except AgentIssue as issue:
            return failure(issue)
        if state["route"] == "short":
            turn.plan = plan
            return {"status": "running"} | business_fields(plan)
        return {"status": "running"}

    def continue_or_finish(self, state: AgentState, runtime: Runtime[Turn]) -> str:
        if state["status"] == "repair":
            return "repair_query"
        if state["status"] == "running" and state["current_step"] < len(
            runtime.context.steps
        ):
            return "execute_next_tool"
        return "compose_response"

    def compose_response(self, state: AgentState, runtime: Runtime[Turn]) -> AgentState:
        turn = runtime.context
        scope = turn.pending_scope
        pending: AgentState = {}
        if self.semantic_confirmation:
            pending["conversation_pending_candidate"] = (
                turn.pending_candidate.model_dump(mode="json")
                if turn.pending_candidate and state["status"] == "needs_clarification"
                else None
            )
        if self.local_dialogue:
            pending["conversation_pending_scope"] = (
                scope.model_dump(mode="json")
                if scope and state["status"] == "needs_clarification"
                else None
            )
        if state["status"] != "running":
            return pending
        if monotonic() >= turn.deadline:
            return failure(AgentIssue("timeout", "任务已达到总时限。"))
        if turn.successful_steps == 0 or turn.analysis_empty:
            updates: AgentState = {
                "status": "empty",
                "response": "查询范围内没有匹配数据。",
            }
        else:
            updates = {
                "status": "success",
                "response": "已完成查询，可查看各步骤结果与证据。",
            }
            if turn.empty_steps:
                updates["response"] = (
                    "已完成查询，部分步骤没有匹配数据，可查看各步骤结果。"
                )
        if getattr(self.planner, "review_enabled", False) is True and turn.data_results:
            evidence = tuple(
                {
                    "step_id": step_id,
                    "status": result.status,
                    "metric": result.metric_id
                    if isinstance(result, QueryResult)
                    else result.request.metric_id,
                    "row_count": result.row_count
                    if isinstance(result, QueryResult)
                    else result.aligned_group_count,
                    "contribution_status": result.contribution_status
                    if isinstance(result, AnalysisResult)
                    else None,
                }
                for step_id, result in turn.data_results.items()
            )
            try:
                focus = self._plan(
                    turn, self.planner.review_evidence, EvidenceFocus, evidence=evidence
                )
                if focus.step_id is not None and focus.step_id not in turn.data_results:
                    raise AgentIssue("invalid_plan", "模型选择了不存在的证据。")
                turn.focus_step_id = focus.step_id
            except AgentIssue as issue:
                return failure(issue)
        if state["route"] == "short":
            updates["conversation_analysis"] = None
            updates["conversation_summary"] = business_fields(turn.plan)["query_plan"]
            updates["conversation_provenance"] = turn.provenance
            regions = next(
                (item for item in turn.plan.filters if item.field == "customer_state"),
                None,
            )
            retained = (
                turn.recent_states
                if state.get("conversation_summary")
                and state["conversation_summary"]["metric_id"] == turn.plan.metric_id
                and state["conversation_summary"]["time_range"]
                == turn.plan.time_range.model_dump(mode="json")
                else ()
            )
            if not regions or regions.operator == "ne":
                updates["conversation_recent_states"] = []
            elif regions.operator == "in":
                updates["conversation_recent_states"] = regions.value[-2:]
            else:
                previous = [item for item in retained if item != regions.value]
                updates["conversation_recent_states"] = [*previous, regions.value][-2:]
            entities_snapshot = []
            if len(turn.plan.dimensions) == 1 and turn.plan.dimensions[0] in {
                "customer_state",
                "product_category",
                "seller_id",
            }:
                dim = turn.plan.dimensions[0]
                query_res = next(
                    (
                        item
                        for item in turn.data_results.values()
                        if isinstance(item, QueryResult) and item.dimensions == [dim]
                    ),
                    None,
                )
                if query_res and query_res.rows:
                    values = [
                        str(row[0])
                        for row in query_res.rows[:5]
                        if row and row[0] is not None
                    ]
                    if values:
                        entities_snapshot = [{"dimension": dim, "values": values}]
            updates["conversation_last_entities"] = entities_snapshot
        elif state["route"] == "multi":
            analyses = [
                result
                for result in turn.data_results.values()
                if isinstance(result, AnalysisResult)
            ]
            updates["conversation_analysis"] = (
                analyses[0].request.model_dump(mode="json")
                if len(analyses) == 1
                else None
            )
            updates["conversation_summary"] = None
            updates["conversation_provenance"] = {}
            updates["conversation_recent_states"] = []
            queries = [step for step in turn.steps if step.tool_name == QUERY]
            if turn.task.task_type == "report" and len(queries) == 1:
                source = queries[0]
                updates["conversation_summary"] = business_fields(source.arguments)[
                    "query_plan"
                ]
                updates["conversation_provenance"] = turn.provenance.get(
                    source.step_id, {}
                )
        return updates | pending

    def compile(self, checkpointer):
        graph = StateGraph(AgentState, context_schema=Turn)
        nodes = (
            "parse_request",
            "classify_task",
            "merge_context",
            "retrieve_context",
            "build_query_plan",
            "validate_plan",
            "prepare_definition",
            "build_task_plan",
            "validate_task_plan",
            "execute_next_tool",
            "validate_tool_result",
            "repair_query",
            "compose_response",
        )
        for node in nodes:
            graph.add_node(node, getattr(self, node))

        def when_running(source, target):
            graph.add_conditional_edges(
                source,
                lambda state: state["status"] == "running",
                {True: target, False: "compose_response"},
            )

        graph.add_edge(START, "parse_request")
        graph.add_edge("parse_request", "classify_task")
        when_running("classify_task", "merge_context")
        graph.add_conditional_edges(
            "merge_context",
            lambda state: state["route"] if state["status"] == "running" else "finish",
            {
                "short": "build_query_plan" if self.interactive else "retrieve_context",
                "multi": "build_task_plan",
                "definition": "prepare_definition",
                "finish": "compose_response",
            },
        )
        when_running("retrieve_context", "build_query_plan")
        when_running("build_query_plan", "validate_plan")
        when_running("build_task_plan", "validate_task_plan")
        for node in (
            "validate_plan",
            "prepare_definition",
            "validate_task_plan",
            "repair_query",
        ):
            when_running(node, "execute_next_tool")
        graph.add_edge("execute_next_tool", "validate_tool_result")
        graph.add_conditional_edges(
            "validate_tool_result",
            self.continue_or_finish,
            ["repair_query", "execute_next_tool", "compose_response"],
        )
        graph.add_edge("compose_response", END)
        return graph.compile(checkpointer=checkpointer)
