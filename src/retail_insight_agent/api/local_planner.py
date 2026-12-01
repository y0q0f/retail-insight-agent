"""Local rules for common ChatBI sales queries and contextual follow-ups."""

import json
import re

from ..agent import PlanningContext
from ..query.language import (
    ALL_YEARS,
    DATE,
    ISO_DATE,
    ITEM_BREAKDOWN,
    ITEM_GRAIN_HINT,
    KNOWLEDGE,
    MULTI,
    STATES,
    _metric_matches,
    interpret_query,
    named_periods,
    normalize,
)
from .context_patch import context_patch
from .demo import METRIC, DemoPlanner, _key
from .multistep import CHART_WORDS, REPORT_WORDS, composed_task

CATEGORY_FOLLOW_UP = re.compile(
    r"(?P<state>[a-z]{2})州(?:的)?(?:商品)?类目(?:的)?(?:商品)?销售额(?:呢|是多少)?"
)

YEAR_REPLY = re.compile(r"(?P<year>[0-9]{4})(?:年(?:的)?)?")
ALL_YEARS_REPLY = re.compile(rf"(?:{ALL_YEARS.pattern})(?:的)?")
CATEGORY_REPLY = re.compile(
    r"(?:按(?:照)?|看|拆成)?(?:商品)?(?:类目|类别)(?:就行|即可)?"
)


def resolve_query_follow_up(previous_message: str, message: str) -> str:
    """Complete an explicit coverage or grain reply using the current question."""
    previous = normalize(previous_message).rstrip("。？！!?")
    reply = _key(message)
    if CATEGORY_REPLY.fullmatch(reply) and ITEM_BREAKDOWN.search(previous):
        return ITEM_BREAKDOWN.sub("按商品类目", previous)
    if (
        ALL_YEARS_REPLY.fullmatch(reply)
        and not MULTI.search(previous)
        and not (
            DATE.search(previous)
            or ISO_DATE.search(previous)
            or named_periods(previous)
        )
    ):
        return previous if ALL_YEARS.search(previous) else f"{previous}，所有年份"
    return resolve_sales_year(previous_message, message)


def resolve_sales_year(previous_message: str, message: str) -> str:
    """Fill or replace the year of the preceding monthly sales query."""
    previous = normalize(previous_message)
    year = YEAR_REPLY.fullmatch(_key(message))
    dates = list(DATE.finditer(previous))
    if not year or MULTI.search(previous):
        return message
    if not dates and len(periods := named_periods(previous)) == 1:
        [period] = periods
        group = "whole_year" if period["whole_year"] else "year"
        if period[group]:
            start, end = period.span(group)
            return f"{previous[:start]}{year['year']}{previous[end:]}"
        start = period.start()
        return f"{previous[:start]}{year['year']}年{previous[start:]}"
    if len(dates) != 1:
        return message
    [question] = dates
    if question["year"]:
        start, end = question.span("year")
        return f"{previous[:start]}{year['year']}{previous[end:]}"
    month_start = question.start("month")
    return f"{previous[:month_start]}{year['year']}年{previous[month_start:]}"


def _clarify(message: str) -> str:
    return json.dumps(
        {"task_type": "clarify", "clarification_question": message}, ensure_ascii=False
    )


class LocalChatPlanner(DemoPlanner):
    """Build QueryPlan fields from input; keep the existing guided demo presets."""

    dialogue_scope = True

    def __init__(self, metrics, max_rows, *, dataset_range=None, entities=None):
        self.metrics = metrics
        self.max_rows = max_rows
        self.dataset_range = dataset_range
        self.entities = entities

    def classify(self, context: PlanningContext) -> str:
        if context.approved_query_scope is not None:
            return json.dumps({"task_type": "simple_query"})
        message = _key(context.message)
        if ITEM_BREAKDOWN.search(message):
            scope = interpret_query(
                context.message,
                self.metrics,
                self.max_rows,
                dataset_range=self.dataset_range,
                entities=self.entities,
            )
            return _clarify(scope.message or ITEM_GRAIN_HINT)
        if YEAR_REPLY.fullmatch(message):
            return _clarify("请同时告诉我月份和要查询的指标。")
        if (
            context.previous_plan
            and KNOWLEDGE.search(message)
            and not _metric_matches(message, self.metrics)
        ):
            return json.dumps(
                {
                    "task_type": "definition",
                    "metric_id": context.previous_plan.metric_id,
                }
            )
        if match := CATEGORY_FOLLOW_UP.fullmatch(message):
            if match["state"].upper() not in STATES:
                return _clarify("请提供有效的巴西买家州缩写。")
            if context.previous_plan and context.previous_plan.metric_id != METRIC:
                return _clarify("请补充要查询商品销售额的年份和月份。")
            return json.dumps(
                {
                    "task_type": "simple_query",
                    "context_mode": "follow_up",
                    "replace_dimensions": True,
                }
            )
        preset = super().classify(context)
        if json.loads(preset)["task_type"] != "clarify":
            return preset
        try:
            if (CHART_WORDS.search(message) or REPORT_WORDS.search(message)) and (
                task := composed_task(
                    context.message,
                    self.metrics,
                    self.max_rows,
                    previous=context.previous_plan,
                    previous_analysis=context.previous_analysis,
                    dataset_range=self.dataset_range,
                    entities=self.entities,
                )
            ):
                return json.dumps(
                    {
                        "task_type": task.task_type,
                        "context_mode": "follow_up"
                        if context.previous_plan
                        and re.search(r"刚才|上一轮|上一张", message)
                        else "new",
                    }
                )
            patch = context_patch(
                context.message,
                context.previous_plan,
                self.metrics,
                self.max_rows,
                recent_states=context.recent_states,
                entities=self.entities,
                last_entities=context.last_entities,
            )
            if patch:
                return json.dumps(
                    {
                        "task_type": "simple_query",
                        "context_mode": "follow_up",
                        "replace_dimensions": patch.replace_dimensions,
                        "replace_filters": patch.replace_filters,
                    }
                )
            task = composed_task(
                context.message,
                self.metrics,
                self.max_rows,
                previous=context.previous_plan,
                previous_analysis=context.previous_analysis,
                dataset_range=self.dataset_range,
                entities=self.entities,
            )
            if task:
                return json.dumps(
                    {
                        "task_type": task.task_type,
                        "context_mode": "follow_up"
                        if context.previous_plan
                        else "new",
                    }
                )
        except (ValueError, OverflowError) as error:
            hint = str(error)
            return _clarify(
                hint
                if re.search(r"[\u3400-\u9fff]", hint)
                else "请核对分析期间和范围。"
            )
        request = interpret_query(
            context.message,
            self.metrics,
            self.max_rows,
            dataset_range=self.dataset_range,
            entities=self.entities,
        )
        if request.message:
            return _clarify(request.message)
        if request.metric_definition:
            return json.dumps(
                {"task_type": "definition", "metric_id": request.metric_definition}
            )
        return json.dumps({"task_type": "simple_query"})

    def build_query_plan(self, context: PlanningContext) -> str:
        if context.approved_query_scope is not None and not context.repair_step:
            return context.approved_query_scope.model_dump_json(exclude_none=True)
        if context.repair_step:
            return super().build_query_plan(context)
        message = _key(context.message)
        if match := CATEGORY_FOLLOW_UP.fullmatch(message):
            return json.dumps(
                {
                    "dimensions": ["product_category"],
                    "filters": [
                        {
                            "field": "customer_state",
                            "operator": "eq",
                            "value": match["state"].upper(),
                        }
                    ],
                }
            )
        if json.loads(super().classify(context))["task_type"] != "clarify":
            return super().build_query_plan(context)
        if patch := context_patch(
            context.message,
            context.previous_plan,
            self.metrics,
            self.max_rows,
            recent_states=context.recent_states,
            entities=self.entities,
            last_entities=context.last_entities,
        ):
            return patch.plan.model_dump_json(exclude_unset=True)
        request = interpret_query(
            context.message,
            self.metrics,
            self.max_rows,
            dataset_range=self.dataset_range,
            entities=self.entities,
        )
        if request.plan is None:
            return json.dumps(
                {
                    "clarification_question": request.message
                    or "请补充要查询的指标和时间。"
                },
                ensure_ascii=False,
            )
        return request.plan.model_dump_json(exclude_none=True)

    def build_task_plan(self, context: PlanningContext) -> str:
        if json.loads(super().classify(context))["task_type"] == "attribution":
            return super().build_task_plan(context)
        if task := composed_task(
            context.message,
            self.metrics,
            self.max_rows,
            previous=context.previous_plan,
            previous_analysis=context.previous_analysis,
            dataset_range=self.dataset_range,
            entities=self.entities,
        ):
            return task.model_dump_json(exclude_none=True)
        raise ValueError("缺少可执行的多步骤任务。")
