from collections.abc import Callable
from contextlib import suppress
from contextvars import copy_context
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import BoundedSemaphore, Thread
from time import monotonic
from typing import TypeVar

from ..analysis import AnalysisResult
from ..query import QueryPlan, QueryResult
from .dialogue import PendingScope
from .models import AgentIssue, Intent, TaskPlan
from .tools import ToolResult, ValidatedStep

T = TypeVar("T")


@dataclass
class Turn:
    message: str
    deadline: float
    pending_question: str | None = None
    request_id: str | None = None
    provenance: dict = field(default_factory=dict)
    previous_provenance: dict = field(default_factory=dict)
    model_calls: int = 0
    focus_step_id: str | None = None
    intent: Intent | None = None
    previous: QueryPlan | None = None
    recent_states: tuple[str, ...] = ()
    last_entities: tuple[dict, ...] = ()
    previous_analysis: dict | None = None
    pending_scope: PendingScope | None = None
    semantic_draft: bool = False
    pending_candidate: QueryPlan | None = None
    confirmed_candidate: QueryPlan | None = None
    plan: QueryPlan | None = None
    approved_query_scope: QueryPlan | None = None
    task: TaskPlan | None = None
    composed_task: bool = False
    clarification: str | None = None
    knowledge: tuple[dict, ...] = ()
    steps: list[ValidatedStep] = field(default_factory=list)
    latest: ToolResult | None = None
    results: dict[str, dict] = field(default_factory=dict)
    data_results: dict[str, QueryResult | AnalysisResult] = field(default_factory=dict)
    progress: Callable[[str, str, float | None], None] | None = None
    analysis_summary: str | None = None
    analysis_empty: bool = False
    empty_steps: int = 0
    successful_steps: int = 0

    def notify(self, step: str, status: str, elapsed_ms: float | None = None) -> None:
        if self.progress is not None:
            with suppress(Exception):
                self.progress(step, status, elapsed_ms)


class CallGate:
    """Bound waiting time and enforce local and optional distributed concurrency caps."""

    def __init__(self, *, local_concurrency: int = 1, distributed_semaphore=None):
        self.slot = BoundedSemaphore(local_concurrency)
        self.distributed_semaphore = distributed_semaphore

    def call(self, deadline: float, operation: Callable[[], T]) -> T:
        remaining = deadline - monotonic()
        if remaining <= 0 or not self.slot.acquire(timeout=remaining):
            raise AgentIssue("timeout", "任务已达到总时限。")
        lease_id = None
        acquired_distributed = False
        thread_started = False
        try:
            if monotonic() >= deadline:
                raise AgentIssue("timeout", "任务已达到总时限。")
            if self.distributed_semaphore is not None:
                try:
                    lease_id = self.distributed_semaphore.acquire()
                    acquired_distributed = True
                except Exception as error:
                    category = getattr(error, "code", "concurrency_limit")
                    raise AgentIssue(category, str(error)) from error
            completed: Queue[tuple[T | None, Exception | None]] = Queue(maxsize=1)

            def release_all() -> None:
                try:
                    if acquired_distributed and self.distributed_semaphore is not None:
                        self.distributed_semaphore.release(lease_id)
                finally:
                    self.slot.release()

            def run() -> None:
                try:
                    completed.put((operation(), None))
                except Exception as error:  # noqa: BLE001 - transfer callback errors to the graph
                    completed.put((None, error))
                finally:
                    release_all()

            Thread(target=copy_context().run, args=(run,), daemon=True).start()
            thread_started = True
            try:
                value, error = completed.get(timeout=max(0, deadline - monotonic()))
            except Empty as expired:
                raise AgentIssue("timeout", "任务已达到总时限。") from expired
            if monotonic() >= deadline:
                raise AgentIssue("timeout", "任务已达到总时限。")
            if error is not None:
                raise error
            return value
        finally:
            if not thread_started:
                if acquired_distributed and self.distributed_semaphore is not None:
                    self.distributed_semaphore.release(lease_id)
                self.slot.release()
