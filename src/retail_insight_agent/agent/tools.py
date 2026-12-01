from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, ClassVar, Literal

from pydantic import Field, StringConstraints, ValidationError

from ..analysis import AnalysisRequest, AnalysisResult, analyze_metric_change
from ..analysis.models import AnalysisIssue
from ..analysis.service import build_analysis_queries
from ..delivery.artifacts import ArtifactStore
from ..delivery.charts import create_chart
from ..delivery.models import (
    Chart,
    DeliveryIssue,
    ReportDocument,
    ReportFormat,
    ReportResult,
)
from ..delivery.views import analysis_view, query_view
from ..query import (
    MetricDefinitionInput,
    MetricDefinitionResult,
    QueryPlan,
    QueryResult,
    QueryTools,
)
from ..query.models import QueryIssue, StrictModel, Text
from ..query.plan_validator import parse_plan, validate_plan
from ..semantic.retriever import Retriever
from .models import AgentIssue, StepId

RETRIEVE = "retrieve_knowledge"
DEFINITION = "get_metric_definition"
QUERY = "query_data"
ANALYZE = "analyze_metric_change"
CHART = "create_chart"
REPORT = "export_report"


class KnowledgeInput(StrictModel):
    question: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    top_k: int = Field(default=5, ge=1, le=8)
    kind: Literal["metric", "schema", "relationship", "rule", "sql_example"] | None = (
        None
    )
    metric_id: Text | None = None
    table: Text | None = None
    include_metric_candidates: bool = False


class KnowledgeDocument(StrictModel):
    doc_id: str
    source_path: str
    kind: str
    title: str
    text: str


class KnowledgeResult(StrictModel):
    status: Literal["success", "empty"]
    documents: list[KnowledgeDocument]


class QueryReferences(StrictModel):
    baseline_total: StepId
    current_total: StepId
    baseline_groups: StepId | None = None
    current_groups: StepId | None = None


class AnalysisArguments(AnalysisRequest):
    query_refs: QueryReferences = Field(
        description=(
            "IDs of earlier, explicitly depended-on query_data steps. Totals are required "
            "for both periods. Add both group references for a supported contribution dimension. "
            "All referred queries must match the request and omit limit; top_n is display-only."
        )
    )

    def request(self) -> AnalysisRequest:
        return AnalysisRequest.model_validate(self.model_dump(exclude={"query_refs"}))


class ChartArguments(StrictModel):
    source_step_id: StepId
    kind: Literal["bar", "line", "horizontal_bar", "pie"] = "bar"
    x_field: Text | None = None
    y_field: Text | None = None


class ReportArguments(StrictModel):
    source_step_id: StepId
    format: ReportFormat
    additional_source_step_ids: list[StepId] = Field(default_factory=list, max_length=4)
    include_chart: bool = False


DeliveryArguments = ChartArguments | ReportArguments
ToolArguments = (
    KnowledgeInput
    | MetricDefinitionInput
    | QueryPlan
    | AnalysisArguments
    | DeliveryArguments
)
ToolResult = (
    KnowledgeResult
    | MetricDefinitionResult
    | QueryResult
    | AnalysisResult
    | Chart
    | ReportResult
)


@dataclass(frozen=True)
class ValidatedStep:
    step_id: str
    tool_name: str
    arguments: ToolArguments


class ToolRegistry:
    input_models: ClassVar = MappingProxyType(
        {
            RETRIEVE: KnowledgeInput,
            DEFINITION: MetricDefinitionInput,
            QUERY: QueryPlan,
            ANALYZE: AnalysisArguments,
        }
    )
    output_models: ClassVar = MappingProxyType(
        {
            RETRIEVE: KnowledgeResult,
            DEFINITION: MetricDefinitionResult,
            QUERY: QueryResult,
            ANALYZE: AnalysisResult,
        }
    )

    def __init__(
        self,
        query_tools: QueryTools,
        retriever: Retriever,
        artifact_store: ArtifactStore | None = None,
    ):
        self.query_tools = query_tools
        self.retriever = retriever
        self.artifact_store = artifact_store
        if artifact_store is not None:
            self.input_models = MappingProxyType(
                {**self.input_models, CHART: ChartArguments, REPORT: ReportArguments}
            )
            self.output_models = MappingProxyType(
                {**self.output_models, CHART: Chart, REPORT: ReportResult}
            )

    def prepare(self, step_id: str, name: str, raw: dict | QueryPlan) -> ValidatedStep:
        if name not in self.input_models:
            raise AgentIssue("unknown_tool", "任务包含未启用的工具。")
        try:
            if name == QUERY:
                arguments = parse_plan(raw)
                validate_plan(
                    arguments, self.query_tools.metrics, self.query_tools.limits
                )
            else:
                arguments = self.input_models[name].model_validate(raw)
                if (
                    getattr(arguments, "metric_id", None) is not None
                    and arguments.metric_id not in self.query_tools.metrics
                ):
                    raise AgentIssue("unknown_metric", "所选工具引用了未知指标。")
        except QueryIssue as error:
            raise AgentIssue(error.category.value, str(error)) from error
        except ValidationError as error:
            raise AgentIssue(
                "invalid_tool_arguments", "工具参数与输入 Schema 不符。"
            ) from error
        return ValidatedStep(step_id, name, arguments)

    def validate_references(
        self,
        step: ValidatedStep,
        dependencies: list[str],
        earlier: dict[str, ValidatedStep],
    ) -> None:
        arguments = step.arguments
        if isinstance(arguments, (ChartArguments, ReportArguments)):
            source_ids = [arguments.source_step_id]
            if isinstance(arguments, ReportArguments):
                source_ids.extend(arguments.additional_source_step_ids)
            if len(source_ids) != len(set(source_ids)) or any(
                source_id not in dependencies
                or source_id not in earlier
                or earlier[source_id].tool_name not in {QUERY, ANALYZE}
                for source_id in source_ids
            ):
                raise AgentIssue(
                    "invalid_delivery_reference",
                    "展示与导出只引用本轮声明依赖的前序查询或分析。",
                )
            return
        if not isinstance(arguments, AnalysisArguments):
            return
        try:
            plans = build_analysis_queries(self.query_tools, arguments.request())
        except AnalysisIssue as issue:
            raise AgentIssue(issue.category, str(issue)) from issue
        references = arguments.query_refs.model_dump(exclude_none=True)
        if plans.keys() != references.keys() or len(set(references.values())) != len(
            references
        ):
            raise AgentIssue(
                "invalid_query_reference",
                "分析引用必须完整匹配所需的两期总值与分组角色。",
            )
        for role, source_id in references.items():
            source = earlier.get(source_id)
            if (
                source_id not in dependencies
                or source is None
                or not isinstance(source.arguments, QueryPlan)
            ):
                raise AgentIssue(
                    "invalid_query_reference", "分析只能引用本轮已声明依赖的前序查询。"
                )
            if source.arguments.model_dump(exclude={"order_by"}) != plans[
                role
            ].model_dump(exclude={"order_by"}):
                raise AgentIssue(
                    "invalid_query_reference",
                    "引用查询必须匹配指标、日期、筛选和维度，并返回完整分组。",
                )

    def run(
        self,
        step: ValidatedStep,
        data_results: dict[str, QueryResult | AnalysisResult] | None = None,
        *,
        session_id: str = "",
    ) -> ToolResult:
        arguments = step.arguments
        if isinstance(arguments, QueryPlan):
            raw = self.query_tools.query_data(arguments)
        elif isinstance(arguments, MetricDefinitionInput):
            raw = self.query_tools.get_metric_definition(arguments.metric_id)
        elif isinstance(arguments, AnalysisArguments):
            references = arguments.query_refs.model_dump(exclude_none=True)
            available = data_results or {}
            if not all(
                isinstance(available.get(source), QueryResult)
                for source in references.values()
            ):
                raise AgentIssue(
                    "invalid_query_reference", "分析引用的查询尚未成功完成。"
                )
            try:
                raw = analyze_metric_change(
                    self.query_tools,
                    arguments.request(),
                    resolved_results={
                        role: available[source] for role, source in references.items()
                    },
                    step_ids=references,
                )
            except AnalysisIssue as issue:
                raise AgentIssue(issue.category, str(issue)) from issue
        elif isinstance(arguments, (ChartArguments, ReportArguments)):

            def view(source_id):
                source = (data_results or {}).get(source_id)
                if source is None:
                    raise AgentIssue(
                        "invalid_delivery_reference", "引用的查询或分析结果不可用。"
                    )
                raw_source = source.model_dump(mode="json")
                return (
                    analysis_view(raw_source)
                    if isinstance(source, AnalysisResult)
                    else query_view(raw_source)
                )

            data = view(arguments.source_step_id)
            try:
                if isinstance(arguments, ChartArguments):
                    raw = create_chart(
                        data,
                        kind=arguments.kind,
                        x_field=arguments.x_field,
                        y_field=arguments.y_field,
                    )
                else:
                    if self.artifact_store is None or not session_id:
                        raise DeliveryIssue("report_failed", "报告服务当前不可用。")
                    if (
                        coverage := getattr(self.query_tools, "dataset_coverage", None)
                    ) and any(
                        item["start"] < coverage.start.isoformat()
                        or item["end"] > coverage.end.isoformat()
                        for item in data.evidence.time_ranges
                    ):
                        data.summary += f" 查询期间超出数仓覆盖范围，仅汇总已有记录。覆盖区间 [{coverage.start}, {coverage.end})。"
                    delivery = data
                    if arguments.additional_source_step_ids or arguments.include_chart:
                        chart = create_chart(data) if arguments.include_chart else None
                        delivery = ReportDocument(
                            main=data,
                            sections=[
                                view(ref)
                                for ref in arguments.additional_source_step_ids
                            ],
                            chart=chart
                            if chart and chart.status == "success"
                            else None,
                        )
                    raw = ReportResult(
                        artifact=self.artifact_store.export(
                            session_id, delivery, arguments.format
                        )
                    )
            except DeliveryIssue as issue:
                raise AgentIssue(issue.code, str(issue)) from issue
        else:
            hits = self.retriever.search(
                arguments.question,
                top_k=arguments.top_k,
                kind=arguments.kind,
                metric_id=arguments.metric_id,
                table=arguments.table,
            )
            if arguments.include_metric_candidates and arguments.kind is None:
                metric_hits = self.retriever.search(
                    arguments.question,
                    top_k=min(3, arguments.top_k),
                    kind="metric",
                    metric_id=arguments.metric_id,
                    table=arguments.table,
                )
                candidates = {hit.document.doc_id: hit for hit in [*metric_hits, *hits]}
                hits = list(candidates.values())[: arguments.top_k]
            raw = KnowledgeResult(
                status="success" if hits else "empty",
                documents=[
                    KnowledgeDocument(
                        doc_id=hit.document.doc_id,
                        source_path=hit.document.source_path,
                        kind=hit.document.kind,
                        title=hit.document.title,
                        text=hit.document.text,
                    )
                    for hit in hits
                ],
            )
        try:
            result = self.output_models[step.tool_name].model_validate(raw.model_dump())
        except (AttributeError, ValidationError) as error:
            raise AgentIssue(
                "invalid_tool_result", "工具返回内容与输出 Schema 不符。"
            ) from error
        if (
            isinstance(result, QueryResult)
            and result.status in {"success", "empty"}
            and (
                result.metric_id != arguments.metric_id
                or result.row_count != len(result.rows)
                or any(len(row) != len(result.columns) for row in result.rows)
            )
        ):
            raise AgentIssue("invalid_tool_result", "查询结果与指标或结果列不符。")
        if (
            isinstance(result, MetricDefinitionResult)
            and result.status == "success"
            and (
                result.definition is None
                or result.definition.metric_id != arguments.metric_id
            )
        ):
            raise AgentIssue("invalid_tool_result", "指标定义未匹配工具请求。")
        if result.status in {"error", "needs_clarification"} and result.error is None:
            raise AgentIssue("invalid_tool_result", "工具错误缺少结构化状态。")
        return result


def argument_summary(step: ValidatedStep) -> dict:
    args = step.arguments
    if isinstance(args, QueryPlan):
        summary = {
            "metric_id": args.metric_id,
            "dimensions": args.dimensions,
            "filters": [
                {"field": item.field, "operator": item.operator}
                for item in args.filters
            ],
            "limit": args.limit,
        }
        if args.min_metric_exclusive is not None:
            summary["min_metric_exclusive"] = args.min_metric_exclusive
        if args.share_top_n is not None:
            summary["share_top_n"] = args.share_top_n
        return summary
    if isinstance(args, MetricDefinitionInput):
        return {"metric_id": args.metric_id}
    if isinstance(args, AnalysisArguments):
        return {
            "metric_id": args.metric_id,
            "dimension": args.dimension,
            "query_refs": args.query_refs.model_dump(exclude_none=True),
        }
    if isinstance(args, ReportArguments):
        return args.model_dump(mode="json", exclude_defaults=True)
    if isinstance(args, ChartArguments):
        return args.model_dump(mode="json")
    return {"kind": args.kind, "top_k": args.top_k, "metric_id": args.metric_id}
