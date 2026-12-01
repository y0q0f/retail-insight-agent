from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, localcontext

from ..query import QueryPlan, QueryResult, QueryTools
from ..query.models import QueryIssue
from ..query.plan_validator import validate_plan
from ..query.views import VIEW
from .calculation import compare, normalize_groups, numeric, reconcile_groups
from .models import (
    AnalysisIssue,
    AnalysisRequest,
    AnalysisResult,
    AnalysisTolerance,
    QueryEvidence,
    Role,
)

REASONS = {
    "unsupported": "该指标与维度组合只支持总体对比，分组值不能直接相加解释总体变化。",
    "missing_total": "至少一期总值为空，无法计算变化或归一化贡献。",
    "reconciliation_failed": "至少一项两期总值或差值对账未通过，仅展示分组差值。",
    "near_zero": "总变化为零或接近零，贡献率分母不稳定。",
}
NOTE = "贡献率是对净变化的份额，可能为负或超过 100%，仅用于描述性分析。"


def analysis_scopes(metrics, request: AnalysisRequest) -> dict[Role, QueryPlan]:
    if request.metric_id not in metrics:
        raise AnalysisIssue("unknown_metric", "分析请求引用了未知指标。")
    metric, _ = metrics[request.metric_id]
    if (
        request.dimension is not None
        and request.dimension not in metric.allowed_dimensions
    ):
        raise AnalysisIssue("unknown_dimension", "该指标不支持所请求的维度。")
    requests: dict[Role, QueryPlan] = {
        "baseline_total": QueryPlan(
            metric_id=request.metric_id,
            time_range=request.baseline_time_range,
            filters=request.filters,
        ),
        "current_total": QueryPlan(
            metric_id=request.metric_id,
            time_range=request.current_time_range,
            filters=request.filters,
        ),
    }
    if request.dimension in metric.contribution_dimensions:
        requests["baseline_groups"] = requests["baseline_total"].model_copy(
            update={"dimensions": [request.dimension]}
        )
        requests["current_groups"] = requests["current_total"].model_copy(
            update={"dimensions": [request.dimension]}
        )
    return requests


def build_analysis_queries(
    query_tools: QueryTools, request: AnalysisRequest
) -> dict[Role, QueryPlan]:
    requests = analysis_scopes(query_tools.metrics, request)
    try:
        for plan in requests.values():
            validate_plan(plan, query_tools.metrics, query_tools.limits)
    except QueryIssue as error:
        raise AnalysisIssue(
            error.category.value, "分析请求的日期、指标或筛选无效。"
        ) from error
    return requests


def _validate_result(
    role: Role, plan: QueryPlan, result: QueryResult, metric, snapshot: str
) -> None:
    if result.status not in {"success", "empty"}:
        code = result.error.category.value if result.error else "invalid_query_evidence"
        raise AnalysisIssue(code, f"分析所需查询未完成（{role}）。")
    if (
        result.metric_id != plan.metric_id
        or result.time_range != plan.time_range
        or result.filters != plan.filters
        or result.dimensions != plan.dimensions
        or result.columns != [*plan.dimensions, plan.metric_id]
        or result.row_count != len(result.rows)
        or any(len(row) != len(result.columns) for row in result.rows)
        or (not plan.dimensions and result.row_count != 1)
        or result.unit != metric.unit
        or result.definition != metric.definition
        or result.default_filters != metric.default_filters
        or result.snapshot_id != snapshot
        or not snapshot
        or not result.executed_sql
        or result.source_views != [VIEW]
        or result.elapsed_ms is None
    ):
        raise AnalysisIssue(
            "invalid_query_evidence", f"查询结果与分析范围或数仓快照不一致（{role}）。"
        )


def _summary(request, metric, baseline, current, comparison, reason):
    profile = (
        f"{metric.display_name}（{metric.unit}）。"
        f"基期 [{request.baseline_time_range.start}, {request.baseline_time_range.end})，"
        f"报告期 [{request.current_time_range.start}, {request.current_time_range.end})。"
    )
    if comparison.delta is None:
        return f"{profile}至少一期指标为空，差值和变化率均留空。{reason or ''}"
    with localcontext(prec=64, rounding=ROUND_HALF_EVEN):
        growth = (
            "基期为零，变化率留空。"
            if comparison.growth_rate is None
            else f"变化率 {comparison.growth_rate:.2%}。"
        )
    return f"{profile}基期 {baseline}，报告期 {current}，差值 {comparison.delta}。{growth}{reason or ''}{NOTE if request.dimension else ''}"


def analyze_metric_change(
    query_tools: QueryTools,
    request: AnalysisRequest,
    *,
    resolved_results: Mapping[Role, QueryResult] | None = None,
    step_ids: Mapping[Role, str] | None = None,
    tolerance: AnalysisTolerance | None = None,
) -> AnalysisResult:
    """Standalone calls dispatch through QueryTools. The Agent supplies trusted in-turn results."""
    plans = build_analysis_queries(query_tools, request)
    metric = query_tools.get_metric_definition(request.metric_id).definition
    if metric is None:
        raise AnalysisIssue("unknown_metric", "无法读取指标口径。")
    if resolved_results is not None and resolved_results.keys() != plans.keys():
        raise AnalysisIssue("invalid_query_evidence", "查询结果角色与分析需求不一致。")
    evidence = []
    results = {}
    for role, plan in plans.items():
        result = (
            query_tools.query_data(plan)
            if resolved_results is None
            else resolved_results[role]
        )
        _validate_result(role, plan, result, metric, query_tools.snapshot)
        results[role] = result
        evidence.append(
            QueryEvidence(
                role=role,
                query_step_id=step_ids.get(role) if step_ids else None,
                time_range=result.time_range,
                dimensions=result.dimensions,
                sql=result.executed_sql,
                parameters=result.parameters,
                source_views=result.source_views,
                snapshot_id=result.snapshot_id,
                elapsed_ms=result.elapsed_ms,
                row_count=result.row_count,
                status=result.status,
            )
        )
    values = [results[role].rows[0][0] for role in ("baseline_total", "current_total")]
    baseline, current = [
        numeric(value) if value is not None else None for value in values
    ]
    comparison = compare(baseline, current)
    groups, count, increase, decrease, reconciliation = [], 0, None, None, None
    status = "unsupported" if request.dimension else "not_requested"
    if "baseline_groups" in results:
        groups, count, increase, decrease, reconciliation, status = reconcile_groups(
            baseline,
            current,
            normalize_groups(results["baseline_groups"].rows),
            normalize_groups(results["current_groups"].rows),
            tolerance or AnalysisTolerance(),
            request.top_n,
        )
    reason = REASONS.get(status)
    return AnalysisResult(
        status="empty" if comparison.delta is None else "success",
        request=request,
        metric=metric,
        baseline=baseline,
        current=current,
        delta=comparison.delta,
        growth_rate=comparison.growth_rate,
        groups=groups,
        aligned_group_count=count,
        largest_increase=increase,
        largest_decrease=decrease,
        reconciliation=reconciliation,
        contribution_status=status,
        contribution_reason=reason,
        evidence=evidence,
        summary=_summary(request, metric, baseline, current, comparison, reason),
    )
