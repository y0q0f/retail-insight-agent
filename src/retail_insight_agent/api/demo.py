import json
import re

METRIC = "item_sales_amount"
JULY = {"start": "2018-07-01", "end": "2018-08-01"}
JUNE = {"start": "2018-06-01", "end": "2018-07-01"}
SP = {"field": "customer_state", "operator": "eq", "value": "SP"}

STATE_QUESTION = "查询 2018 年 7 月各州商品销售额"
CATEGORY_QUESTION = "只看 SP 州，再按商品类目拆分"
ANALYSIS_QUESTION = (
    "对比 2018 年 6 月和 7 月 SP 州商品销售额，按类目拆解并生成图表和报告"
)


def _key(message):
    return re.sub(r"[\s，。！？,!?]+", "", message).casefold()


class DemoPlanner:
    """Offline, allowlisted demo requests. Queries and exports still use real tools."""

    def classify(self, context):
        key = _key(context.message)
        if key == _key(STATE_QUESTION):
            intent = {"task_type": "simple_query"}
        elif key == _key(CATEGORY_QUESTION):
            intent = {
                "task_type": "simple_query",
                "context_mode": "follow_up",
                "replace_dimensions": True,
            }
        elif key == _key(ANALYSIS_QUESTION):
            intent = {"task_type": "attribution"}
        elif key == _key("商品销售额包含运费吗"):
            intent = {"task_type": "definition", "metric_id": METRIC}
        else:
            intent = {
                "task_type": "clarify",
                "clarification_question": "本地演示支持查询七月州销售额、追问 SP 州类目，或对比六月和七月。可选用页面上的演示问题。",
            }
        return json.dumps(intent, ensure_ascii=False)

    def build_query_plan(self, context):
        if context.repair_step:
            return "{}"
        if _key(context.message) == _key(CATEGORY_QUESTION):
            values = {"filters": [SP], "dimensions": ["product_category"]}
        else:
            values = {
                "metric_id": METRIC,
                "time_range": JULY,
                "dimensions": ["customer_state"],
                "order_by": [{"field": METRIC, "direction": "desc"}],
            }
        return json.dumps(values)

    def build_task_plan(self, context):
        steps = []
        refs = {}

        def append(step_id, tool_name, arguments, dependencies=()):
            steps.append(
                {
                    "step_id": step_id,
                    "tool_name": tool_name,
                    "arguments": arguments,
                    "purpose": tool_name,
                    "depends_on": list(dependencies),
                }
            )

        for period, dates in (("baseline", JUNE), ("current", JULY)):
            for shape in ("total", "groups"):
                role = f"{period}_{shape}"
                refs[role] = role
                append(
                    role,
                    "query_data",
                    {
                        "metric_id": METRIC,
                        "time_range": dates,
                        "filters": [SP],
                        "dimensions": ["product_category"] if shape == "groups" else [],
                    },
                )
        append(
            "analysis",
            "analyze_metric_change",
            {
                "metric_id": METRIC,
                "baseline_time_range": JUNE,
                "current_time_range": JULY,
                "filters": [SP],
                "dimension": "product_category",
                "query_refs": refs,
                "top_n": 12,
            },
            refs.values(),
        )
        append(
            "chart",
            "create_chart",
            {
                "source_step_id": "analysis",
                "kind": "bar",
                "x_field": "member",
                "y_field": "delta",
            },
            ("analysis",),
        )
        for format in ("xlsx", "pdf"):
            append(
                format,
                "export_report",
                {"source_step_id": "analysis", "format": format},
                ("analysis",),
            )
        return json.dumps(
            {
                "task_type": "attribution",
                "goal": "compare two periods",
                "expected_output": "analysis and reports",
                "steps": steps,
            }
        )
