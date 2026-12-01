import fcntl
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphRecursionError
from langsmith import tracing_context
from pydantic import Field, ValidationError

from ..delivery.artifacts import ArtifactStore
from ..query import QueryTools
from ..query.models import StrictModel
from ..semantic.retriever import Retriever
from .models import AgentError, AgentLimits, AgentResponse
from .planning import AgentPlanner, PlanningContext
from .runtime import Turn
from .tools import ToolRegistry
from .workflow import Workflow

__all__ = [
    "Agent",
    "AgentLimits",
    "AgentPlanner",
    "AgentResponse",
    "PlanningContext",
    "open_agent",
]


class TurnInput(StrictModel):
    session_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    message: str = Field(min_length=1, max_length=2000)


class Agent:
    def __init__(
        self,
        tools: ToolRegistry,
        planner: AgentPlanner,
        checkpointer,
        limits: AgentLimits,
        *,
        local_concurrency: int = 1,
        distributed_semaphore=None,
    ):
        self.uses_model = type(getattr(planner, "max_model_calls", None)) is int
        self.limits = limits.model_copy()
        self.workflow = Workflow(
            tools,
            planner,
            self.limits,
            local_concurrency=local_concurrency,
            distributed_semaphore=distributed_semaphore,
        )
        self.checkpointer = checkpointer
        self.graph = self.workflow.compile(checkpointer)
        self.lock = Lock()

    def delete_session(self, session_id: str) -> None:
        self.checkpointer.delete_thread(session_id)

    def run(
        self,
        session_id: str,
        message: str,
        *,
        on_progress: Callable[[str, str, float | None], None] | None = None,
        pending_question: str | None = None,
    ) -> AgentResponse:
        request_id = uuid4().hex
        try:
            turn = TurnInput(session_id=session_id, message=message)
        except ValidationError:
            return AgentResponse(
                session_id="",
                request_id=request_id,
                route="clarify",
                status="needs_clarification",
                message="请提供有效的会话标识和查询问题。",
                error=AgentError(
                    category="invalid_request", message="会话标识或查询问题无效。"
                ),
            )
        if not turn.message.strip():
            return AgentResponse(
                session_id=turn.session_id,
                request_id=request_id,
                route="clarify",
                status="needs_clarification",
                message="请提供要查询的问题。",
            )
        deadline = monotonic() + self.limits.timeout_seconds
        if not self.lock.acquire(timeout=self.limits.timeout_seconds):
            return AgentResponse(
                session_id=turn.session_id,
                request_id=request_id,
                route="clarify",
                status="error",
                message="任务等待时间超出总时限。",
                error=AgentError(category="timeout", message="任务已达到总时限。"),
            )
        runtime = Turn(
            turn.message,
            deadline,
            progress=on_progress,
            pending_question=pending_question[:2000] if pending_question else None,
            request_id=request_id,
        )
        try:
            with tracing_context(enabled=False):
                state = self.graph.invoke(
                    {
                        "session_id": turn.session_id,
                        "request_id": request_id,
                        "user_message": None,
                    },
                    {
                        "configurable": {"thread_id": turn.session_id},
                        "recursion_limit": 64,
                    },
                    context=runtime,
                )
        except (sqlite3.Error, GraphRecursionError, ValidationError) as issue:
            code = (
                "resource_limit"
                if isinstance(issue, GraphRecursionError)
                else "configuration_error"
            )
            return AgentResponse(
                session_id=turn.session_id,
                request_id=request_id,
                route="clarify",
                status="error",
                message="无法完成工作流或保存会话。",
                error=AgentError(category=code, message="工作流状态不可用。"),
            )
        finally:
            self.lock.release()
        message = (
            runtime.clarification if state["status"] == "needs_clarification" else None
        )
        if state["status"] in {"success", "empty"}:
            message = runtime.analysis_summary
        message = message or state["response"]
        return AgentResponse(
            session_id=turn.session_id,
            request_id=request_id,
            route=state["route"],
            status=state["status"],
            message=message,
            error=AgentError(category=state["error_category"], message=message)
            if state["error_category"]
            else None,
            tool_call_records=state["tool_call_records"],
            results=runtime.results,
            business_context=state.get("conversation_summary"),
            retrieved_context_ids=state["retrieved_context_ids"],
            focus_step_id=runtime.focus_step_id,
            parameter_provenance=runtime.provenance,
        )


@contextmanager
def open_agent(
    query_tools: QueryTools,
    retriever: Retriever,
    planner: AgentPlanner,
    *,
    checkpoint_path: Path = Path("data/state/agent.sqlite"),
    limits: AgentLimits | None = None,
    artifact_store: ArtifactStore | None = None,
    local_concurrency: int = 1,
    distributed_semaphore=None,
    wal_mode: bool = False,
) -> Iterator[Agent]:
    limits = limits or AgentLimits()
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    if wal_mode:
        with checkpoint_path.with_suffix(".wal.lock").open("a") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            with closing(sqlite3.connect(str(checkpoint_path), timeout=5.0)) as init:
                init.execute("PRAGMA busy_timeout=5000")
                mode = init.execute("PRAGMA journal_mode").fetchone()
                if not mode or str(mode[0]).lower() != "wal":
                    init.execute("PRAGMA journal_mode=WAL")
                SqliteSaver(init).setup()
    with closing(
        sqlite3.connect(
            str(checkpoint_path),
            check_same_thread=False,
            timeout=max(5.0, limits.timeout_seconds)
            if wal_mode
            else min(1.0, limits.timeout_seconds),
        )
    ) as connection:
        if wal_mode:
            connection.execute("PRAGMA busy_timeout=5000")
        yield Agent(
            ToolRegistry(query_tools, retriever, artifact_store),
            planner,
            SqliteSaver(connection),
            limits,
            local_concurrency=local_concurrency,
            distributed_semaphore=distributed_semaphore,
        )
