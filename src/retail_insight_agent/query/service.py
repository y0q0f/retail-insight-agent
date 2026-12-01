from contextlib import closing
from pathlib import Path
from typing import Protocol

import duckdb
from pydantic import ValidationError

from ..semantic.documents import Document
from ..semantic.registry import COUNT_DISTINCT_FIELDS, load_registry
from ..semantic.retriever import Retriever
from ..semantic.schema_extractor import extract_schema, open_catalog
from .compiler import compile_query
from .executor import execute_query, snapshot_id
from .models import (
    ErrorCategory,
    MetricDefinition,
    MetricDefinitionInput,
    MetricDefinitionResult,
    QueryIssue,
    QueryLimits,
    QueryResult,
    ToolError,
)
from .plan_validator import PlanInput, parse_plan, validate_plan
from .views import VIEW

PROVIDER_ERRORS = {
    ErrorCategory.CONFIGURATION_ERROR: "Planner configuration is unavailable.",
    ErrorCategory.AUTHENTICATION_ERROR: "Planner authentication failed.",
    ErrorCategory.QUOTA_ERROR: "Planner quota is unavailable.",
}


class Planner(Protocol):
    def __call__(
        self, question: str, context: tuple[Document, ...], repair: ErrorCategory | None
    ) -> str: ...


def _failure(issue: QueryIssue) -> QueryResult:
    needs_clarification = issue.category == ErrorCategory.SEMANTIC_AMBIGUITY
    return QueryResult(
        status="needs_clarification" if needs_clarification else "error",
        clarification_question=str(issue) if needs_clarification else None,
        error=ToolError(
            category=issue.category, message=str(issue), retryable=issue.repairable
        ),
    )


class QueryTools:
    def __init__(
        self, database: Path, project_root: Path, *, limits: QueryLimits | None = None
    ):
        self.database = database.resolve()
        self.limits = limits or QueryLimits()
        try:
            self.snapshot = snapshot_id(self.database)
            with closing(open_catalog(self.database)) as connection:
                self.metrics, _ = load_registry(
                    project_root, extract_schema(connection)
                )
            if snapshot_id(self.database) != self.snapshot:
                raise QueryIssue(
                    ErrorCategory.CONFIGURATION_ERROR,
                    "Warehouse changed while loading the registry.",
                )
        except (OSError, duckdb.Error, ValueError) as error:
            raise QueryIssue(
                ErrorCategory.CONFIGURATION_ERROR,
                "Could not load the warehouse and metric registry.",
            ) from error

    def get_metric_definition(self, metric_id: str) -> MetricDefinitionResult:
        try:
            metric_id = MetricDefinitionInput(metric_id=metric_id).metric_id
        except ValidationError:
            return MetricDefinitionResult(
                status="error",
                error=ToolError(
                    category=ErrorCategory.PLAN_PARSE_FAILED,
                    message="Invalid metric ID.",
                ),
            )
        if metric_id not in self.metrics:
            return MetricDefinitionResult(
                status="error",
                error=ToolError(
                    category=ErrorCategory.UNKNOWN_METRIC, message="Unknown metric ID."
                ),
            )
        metric, path = self.metrics[metric_id]
        return MetricDefinitionResult(
            status="success",
            definition=MetricDefinition(
                metric_id=metric.metric_id,
                display_name=metric.display_name,
                definition=metric.description,
                unit=metric.unit,
                default_filters=metric.default_filters,
                allowed_dimensions=metric.allowed_dimensions,
                caveats=metric.caveats,
                source_paths=[path, *metric.sources],
                version=metric.version,
            ),
        )

    def _query(self, raw: PlanInput) -> QueryResult:
        plan = parse_plan(raw)
        metric = validate_plan(plan, self.metrics, self.limits)
        compiled = compile_query(plan, metric, self.limits)
        execution = execute_query(self.database, compiled, self.limits, self.snapshot)
        empty = not execution.rows
        if execution.rows and not plan.dimensions:
            value = execution.rows[0][-1]
            empty = value is None or (
                (
                    metric.compiler_key in COUNT_DISTINCT_FIELDS
                    or metric.compiler_key == "count_order_items"
                )
                and value == 0
            )
        error = (
            ToolError(
                category=ErrorCategory.EMPTY_RESULT,
                message="No matching delivered item rows.",
            )
            if empty
            else None
        )
        return QueryResult(
            status="empty" if empty else "success",
            columns=execution.columns,
            rows=execution.rows,
            row_count=len(execution.rows),
            metric_id=metric.metric_id,
            definition=metric.description,
            unit=metric.unit,
            time_range=plan.time_range,
            filters=plan.filters,
            default_filters=metric.default_filters,
            dimensions=plan.dimensions,
            min_metric_exclusive=plan.min_metric_exclusive,
            share_top_n=plan.share_top_n,
            executed_sql=execution.sql,
            parameters=list(compiled.parameters),
            source_views=[VIEW],
            elapsed_ms=execution.elapsed_ms,
            snapshot_id=self.snapshot,
            error=error,
        )

    def query_data(self, plan: PlanInput) -> QueryResult:
        try:
            return self._query(plan)
        except QueryIssue as issue:
            return _failure(issue)

    def query_question(
        self, question: str, retriever: Retriever, planner: Planner
    ) -> QueryResult:
        """Use existing schema retrieval and an injected JSON-only planner."""
        if not question.strip():
            return _failure(
                QueryIssue(ErrorCategory.SEMANTIC_AMBIGUITY, "请提供要查询的问题。")
            )
        if len(question) > 2_000:
            return _failure(
                QueryIssue(ErrorCategory.RESOURCE_LIMIT, "The question is too long.")
            )
        hits = [
            *retriever.search(question, kind="metric", top_k=3),
            *retriever.search(question),
        ]
        context = tuple({hit.document.doc_id: hit.document for hit in hits}.values())
        repair = None
        for attempt in range(2):
            try:
                raw_plan = planner(question, context, repair)
            except QueryIssue as issue:
                if issue.category in PROVIDER_ERRORS:
                    output = _failure(
                        QueryIssue(issue.category, PROVIDER_ERRORS[issue.category])
                    )
                else:
                    output = _failure(
                        QueryIssue(
                            ErrorCategory.PLAN_PARSE_FAILED,
                            "The planner did not return a query plan.",
                        )
                    )
                break
            except Exception:  # noqa: BLE001 - injected planner boundary; avoid exposing provider errors
                output = _failure(
                    QueryIssue(
                        ErrorCategory.PLAN_PARSE_FAILED,
                        "The planner did not return a query plan.",
                    )
                )
                break
            if not isinstance(raw_plan, str):
                output = _failure(
                    QueryIssue(
                        ErrorCategory.PLAN_PARSE_FAILED,
                        "The planner must return JSON text.",
                    )
                )
                break
            try:
                output = self._query(raw_plan)
            except QueryIssue as issue:
                if attempt == 0 and issue.repairable:
                    repair = issue.category
                    continue
                output = _failure(issue)
            break
        return output.model_copy(
            update={"retrieved_context_ids": [document.doc_id for document in context]}
        )
