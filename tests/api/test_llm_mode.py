import json
from contextlib import contextmanager
from types import SimpleNamespace as Box

import pytest
from test_application import create
from test_local_planner import _ask, local_client

from retail_insight_agent.api.planner_settings import ProviderSettings, runtime_provider
from retail_insight_agent.evaluation.provider_pilot import ProviderPlanner

__all__ = ["local_client"]

PLAN = {
    "metric_id": "item_sales_amount",
    "time_range": {"start": "2018-07-01", "end": "2018-08-01"},
}
SIMPLE_SCOPE = {"task_type": "simple_query", **PLAN}


@pytest.fixture
def provider_transport(monkeypatch, tmp_path, request):
    replies, requests = [], []
    for key, value in {
        "RETAIL_PLANNER_MODE": "llm",
        "RETAIL_LIVE_AUTHORIZED": "1",
        "LLM_VERIFIED_BYTE_TOKEN_BOUND": "1",
        "LLM_PROVIDER": "qwen",
        "LLM_MODEL": "test-model",
        "LLM_API_KEY": "test-only-credential",
        "LLM_BASE_URL": "https://provider.invalid/v1",
        "LLM_APPROVED_HOST": "provider.invalid",
        "LLM_APPROVED_MODEL": "test-model",
        "LLM_BUDGET_LEDGER": str(tmp_path / "ledger.sqlite"),
        "LLM_MAX_REQUESTS": "10",
        "LLM_MAX_TOKENS": "70000",
        "LLM_MAX_USD": "1",
        "LLM_INPUT_USD_PER_MILLION": "1",
        "LLM_OUTPUT_USD_PER_MILLION": "2",
    }.items():
        monkeypatch.setenv(key, value)

    def complete(**body):
        request = json.loads(body["messages"][1]["content"])
        requests.append(request)
        assert body["response_format"] == {"type": "json_object"}
        assert body["max_completion_tokens"] == 1190
        assert body["extra_body"] == {"enable_thinking": False}
        assert "test-only-credential" not in str(body)
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return Box(
            usage=Box(prompt_tokens=200, completion_tokens=30),
            choices=[Box(message=Box(content=json.dumps(item)))],
        )

    @contextmanager
    def client(_settings):
        yield Box(chat=Box(completions=Box(create=complete)))

    monkeypatch.setattr(ProviderSettings, "client", client)
    if cap := getattr(request, "param", None):
        original = ProviderPlanner.__init__

        def limited(self, *args, **kwargs):
            original(self, *args, **kwargs)
            self.max_model_calls = cap

        monkeypatch.setattr(ProviderPlanner, "__init__", limited)
    return replies, requests


def test_requires_explicit_enablement(monkeypatch):
    monkeypatch.delenv("RETAIL_PLANNER_MODE", raising=False)
    assert runtime_provider() is None
    monkeypatch.setenv("RETAIL_PLANNER_MODE", "llm")
    monkeypatch.delenv("RETAIL_LIVE_AUTHORIZED", raising=False)
    with pytest.raises(ValueError, match="authorization"):
        runtime_provider()


def test_model_plans_and_actual_evidence_needs_no_third_call(
    provider_transport, local_client
):
    replies, requests = provider_transport
    replies.extend(
        [
            SIMPLE_SCOPE,
            PLAN,
        ]
    )
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "试着看 2018 年七月的商品销售金额")
    assert result["status"] == "completed"
    assert result["table"]["rows"] == [["90.90"]]
    assert [item["schema"]["title"] for item in requests] == [
        "Intent",
        "QueryPlan",
    ]
    assert {key: requests[1]["approved_query_scope"][key] for key in PLAN} == PLAN
    assert result["evidence"]["queries"][0]["row_count"] == 1
    assert [step["step"] for step in result["task_progress"]].count("query_data") == 1
    assert not any(
        step["step"] == "retrieve_knowledge" for step in result["task_progress"]
    )


def test_model_receives_natural_followups_and_context(provider_transport, local_client):
    replies, requests = provider_transport
    replies.extend(
        [
            {"task_type": "clarify", "clarification_question": "哪一年的数据？"},
            SIMPLE_SCOPE,
            PLAN,
            {"task_type": "simple_query", "context_mode": "follow_up"},
            {"filters": [{"field": "customer_state", "operator": "eq", "value": "SP"}]},
            {"task_type": "clarify", "clarification_question": "请给出范围"},
        ]
    )
    owner, token = create(local_client)
    second_owner, second_token = create(local_client)
    assert (
        _ask(local_client, owner, token, "七月有多少销售额")["status"]
        == "needs_clarification"
    )
    assert _ask(local_client, owner, token, "2018年的")["status"] == "completed"
    assert requests[1]["question"] == "2018年的"
    assert requests[1]["pending_question"] == "七月有多少销售额"
    result = _ask(local_client, owner, token, "只看 SP 州")
    assert result["evidence"]["time_ranges"][0]["start"] == "2018-07-01"
    assert requests[4]["previous"]["metric_id"] == PLAN["metric_id"]
    assert _ask(local_client, second_owner, second_token, "那里呢")["evidence"] is None
    assert requests[-1]["previous"] is None


def test_model_full_month_reply_grounds_metric_and_grain(
    provider_transport, local_client
):
    replies, requests = provider_transport
    replies.extend(
        [
            {"task_type": "clarify", "clarification_question": "请给出年月。"},
            SIMPLE_SCOPE,
            PLAN | {"dimensions": ["customer_state"]},
        ]
    )
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "查询各个州的商品销售额")
    assert first["status"] == "needs_clarification"
    assert first["evidence"] is None
    result = _ask(local_client, owner, token, "2018年7月")
    assert result["status"] == "completed"
    assert result["table"]["rows"] == [["SP", "90.90"]]
    assert requests[1]["question"] == "2018年7月"
    assert requests[2]["approved_query_scope"]["dimensions"] == ["customer_state"]
    assert requests[2]["approved_query_scope"]["time_range"] == PLAN["time_range"]


def test_semantic_candidate_is_confirmed_once_in_its_own_session(
    provider_transport, local_client
):
    replies, requests = provider_transport
    candidate = PLAN | {
        "metric_id": "completed_customer_count",
        "dimensions": ["customer_state"],
    }
    replies.extend(
        [{"task_type": "simple_query", "metric_id": candidate["metric_id"]}, candidate]
    )
    owner, token = create(local_client)
    suggested = _ask(local_client, owner, token, "2018年7月各州有多少位收过货的人？")
    assert suggested["status"] == "needs_clarification"
    assert suggested["evidence"] is None
    assert "已送达去重买家数" in suggested["answer"]
    assert "买家州" in suggested["answer"]
    assert "确认执行" in suggested["answer"]
    assert all(step["step"] != "query_data" for step in suggested["task_progress"])
    assert requests[1]["approved_query_scope"] is None

    other, other_token = create(local_client)
    assert _ask(local_client, other, other_token, "确认执行")["evidence"] is None
    confirmed = _ask(local_client, owner, token, "确认执行")
    assert confirmed["status"] == "completed"
    assert confirmed["table"]["rows"] == [["SP", 1]]
    assert len(requests) == 2
    assert _ask(local_client, owner, token, "确认执行")["evidence"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"time_range": {"start": "2018-08-01", "end": "2018-09-01"}},
        {"filters": [{"field": "customer_state", "operator": "eq", "value": "RJ"}]},
        {"dimensions": ["customer_unique_id"]},
    ],
)
def test_semantic_candidate_does_not_persist_invalid_scope(
    provider_transport, local_client, change
):
    replies, requests = provider_transport
    candidate = PLAN | {
        "metric_id": "completed_customer_count",
        "dimensions": ["customer_state"],
    }
    replies.extend(
        [
            {"task_type": "simple_query", "metric_id": candidate["metric_id"]},
            candidate | change,
        ]
    )
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "2018年7月各州有多少位收过货的人？")
    assert result["evidence"] is None
    assert all(step["step"] != "query_data" for step in result["task_progress"])
    assert "确认执行" not in result["answer"]
    assert _ask(local_client, owner, token, "确认执行")["evidence"] is None
    assert len(requests) == 2


def test_semantic_candidate_can_resolve_a_novel_grouping(
    provider_transport, local_client
):
    replies, requests = provider_transport
    replies.extend([SIMPLE_SCOPE, PLAN | {"dimensions": ["customer_state"]}])
    owner, token = create(local_client)
    suggested = _ask(
        local_client, owner, token, "2018年7月的销售额，收货地分别记一笔账。"
    )
    assert suggested["status"] == "needs_clarification"
    assert suggested["evidence"] is None
    assert "分组：买家州" in suggested["answer"]
    result = _ask(local_client, owner, token, "确认执行")
    assert result["table"]["rows"] == [["SP", "90.90"]]
    assert len(requests) == 2


@pytest.mark.parametrize(
    "scenario", ["unknown_metric", "unregistered_tool", "legacy_style", "timeout"]
)
def test_bad_provider_replies_do_not_query(provider_transport, local_client, scenario):
    replies, requests = provider_transport
    if scenario == "unregistered_tool":
        replies.extend(
            [
                {"task_type": "comparison"},
                {
                    "task_type": "comparison",
                    "goal": "总量",
                    "expected_output": "结果",
                    "steps": [
                        {
                            "step_id": "one",
                            "tool_name": "invalid_tool",
                            "purpose": "执行",
                            "arguments": {},
                        }
                    ],
                },
            ]
        )
    elif scenario == "timeout":
        replies.append(TimeoutError("private provider response"))
    else:
        replies.extend(
            [
                SIMPLE_SCOPE,
                PLAN
                | (
                    {"metric_id": "unknown"}
                    if scenario == "unknown_metric"
                    else {"sql": "SELECT 1"}
                ),
            ]
        )
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "2018年七月的商品销售额")
    assert result["status"] == "failed"
    assert all(item["step"] != "query_data" for item in result["task_progress"])
    assert "private provider response" not in str(result)
    if scenario == "timeout":
        assert result["error"]["code"] == "timeout"
        assert _ask(local_client, owner, token, "再查")["error"]["code"] == "timeout"
        assert len(requests) == 1


def test_definition_has_zero_sql(provider_transport, local_client):
    replies, requests = provider_transport
    replies.append({"task_type": "definition", "metric_id": PLAN["metric_id"]})
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "运费计入这个销售额口径吗？")
    assert result["status"] == "completed"
    assert "运费" in result["answer"]
    assert result["evidence"] is None
    assert len(requests) == 1


@pytest.mark.parametrize("provider_transport", [1], indirect=True)
def test_per_turn_cap_stops_before_second_planning_call(
    provider_transport, local_client
):
    replies, requests = provider_transport
    replies.append(SIMPLE_SCOPE)
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "2018年七月的销售额")
    assert result["status"] == "failed"
    assert result["error"]["code"] == "resource_limit"
    assert len(requests) == 1
    assert result["evidence"] is None


@pytest.mark.parametrize(
    ("text", "slots", "clue"),
    [
        ("还想看看那个范围", {"metric_id": "item_sales_amount"}, "日期"),
        ("2018年七月的数据", {"time_range": PLAN["time_range"]}, "指标"),
        (
            "2018-08-01 到 2018-08-01 全国商品销售额",
            {
                "metric_id": "item_sales_amount",
                "time_range": {"start": "2018-08-01", "end": "2018-08-01"},
            },
            "起止日期",
        ),
    ],
)
def test_incomplete_model_scope_gates_retrieval_and_planning(
    provider_transport, local_client, text, slots, clue
):
    replies, requests = provider_transport
    replies.append({"task_type": "simple_query", **slots})
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, text)
    assert result["status"] == "needs_clarification"
    assert clue in result["answer"]
    assert len(requests) == 1
    assert not {entry["step"] for entry in result["task_progress"]} & {
        "retrieve_knowledge",
        "build_query_plan",
        "query_data",
    }


def test_explicit_compound_filters_need_no_grouping(provider_transport, local_client):
    scope = SIMPLE_SCOPE | {"metric_id": "completed_order_count"}
    query = {
        "metric_id": scope["metric_id"],
        "time_range": scope["time_range"],
        "filters": [
            {"field": "customer_state", "operator": "eq", "value": "SP"},
            {
                "field": "product_category",
                "operator": "in",
                "value": ["furniture", "UNKNOWN"],
            },
        ],
    }
    replies, requests = provider_transport
    replies.extend([scope, query])
    owner, token = create(local_client)
    result = _ask(
        local_client,
        owner,
        token,
        "2018年七月 SP 州，类目代码 furniture 和未分类商品合计有多少笔已送达订单？",
    )
    assert result["status"] == "completed"
    assert result["table"] == {"columns": ["completed_order_count"], "rows": [[1]]}
    assert result["evidence"]["filters"] == query["filters"]
    assert requests[1]["approved_query_scope"]["time_range"] == scope["time_range"]


def test_second_decision_cannot_expand_approved_time_range(
    provider_transport, local_client
):
    replies, requests = provider_transport
    replies.extend(
        [
            SIMPLE_SCOPE,
            PLAN | {"time_range": {"start": "2018-01-01", "end": "2019-01-01"}},
        ]
    )
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "2018 年七月各州商品销售额是多少？")
    assert result["status"] == "failed"
    assert result["error"]["code"] == "invalid_plan"
    assert result["evidence"] is None
    assert len(requests) == 2
    assert all(item["step"] != "query_data" for item in result["task_progress"])


@pytest.mark.parametrize("mode", ["new", "follow_up"])
def test_models_cannot_supply_date_without_user_or_history(
    provider_transport, local_client, mode
):
    replies, requests = provider_transport
    replies.append(SIMPLE_SCOPE | {"context_mode": mode})
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "刚才那个地区的销售额呢")
    assert result["status"] == "needs_clarification"
    assert "日期" in result["answer"]
    assert len(requests) == 1
    assert not {item["step"] for item in result["task_progress"]} & {
        "retrieve_knowledge",
        "query_data",
    }


@pytest.mark.parametrize(
    ("patch", "category"),
    [
        ({"dimensions": ["product_category"]}, "semantic_grain"),
        (
            {
                "filters": [
                    {"field": "product_category", "operator": "eq", "value": "made_up"}
                ]
            },
            "semantic_filter",
        ),
        ({"filters": []}, "semantic_filter"),
    ],
)
def test_conflicting_entity_and_grain_cannot_reach_sql(
    provider_transport, local_client, patch, category
):
    replies, requests = provider_transport
    scope = SIMPLE_SCOPE | {"metric_id": "completed_order_count"}
    replies.extend(
        [
            scope,
            PLAN
            | {
                "metric_id": scope["metric_id"],
                "filters": [
                    {
                        "field": "product_category",
                        "operator": "eq",
                        "value": "furniture",
                    }
                ],
            }
            | patch,
        ]
    )
    owner, token = create(local_client)
    result = _ask(
        local_client, owner, token, "2018年七月类目代码 furniture 一共多少已送达订单？"
    )
    assert result["status"] == "failed"
    assert result["error"]["code"] == category
    assert len(requests) == 2
    assert all(item["step"] != "query_data" for item in result["task_progress"])


def test_explicit_grouping_keeps_per_category_distinct_count(
    provider_transport, local_client
):
    replies, _ = provider_transport
    scope = SIMPLE_SCOPE | {"metric_id": "completed_order_count"}
    replies.extend(
        [
            scope,
            PLAN
            | {
                "metric_id": scope["metric_id"],
                "dimensions": ["product_category"],
                "filters": [
                    {
                        "field": "product_category",
                        "operator": "in",
                        "value": ["furniture", "UNKNOWN"],
                    }
                ],
            },
        ]
    )
    owner, token = create(local_client)
    result = _ask(
        local_client,
        owner,
        token,
        "2018年七月类目代码 furniture 和未分类商品，分别按类目统计已送达订单数",
    )
    assert result["status"] == "completed", result["answer"]
    assert result["table"]["rows"] == [["UNKNOWN", 1], ["furniture", 1]]
    assert 'COUNT(DISTINCT "order_id")' in result["evidence"]["queries"][0]["sql"]


def test_model_scope_uses_only_verified_context_and_explicit_month_override(
    provider_transport, local_client
):
    replies, requests = provider_transport
    override = {"start": "2018-08-01", "end": "2018-09-01"}
    replies.extend(
        [
            SIMPLE_SCOPE,
            PLAN | {"dimensions": ["customer_state"]},
            {"task_type": "simple_query", "context_mode": "follow_up"},
            {"time_range": override},
            {
                "task_type": "simple_query",
                "context_mode": "new",
                "metric_id": "item_sales_amount",
            },
        ]
    )
    owner, token = create(local_client)
    assert (
        _ask(local_client, owner, token, "2018年七月按州查询销售额")["status"]
        == "completed"
    )
    result = _ask(local_client, owner, token, "换成八月，其他条件保持")
    assert result["status"] == "completed", result["answer"]
    assert result["evidence"]["time_ranges"] == [override]
    assert result["evidence"]["queries"][0]["dimensions"] == ["customer_state"]
    assert requests[3]["approved_query_scope"]["time_range"] == override
    result = _ask(local_client, owner, token, "新问题：商品销售额是多少")
    assert result["status"] == "needs_clarification"
    assert result["evidence"] is None


def test_multistep_delivery_uses_grounded_ranges_and_order(
    provider_transport, local_client
):
    replies, requests = provider_transport
    replies.append(SIMPLE_SCOPE)
    owner, token = create(local_client)
    result = _ask(
        local_client,
        owner,
        token,
        "比较2018年六月和七月的商品销售额，按买家州拆解贡献，画柱状图，并导出Excel和PDF。",
    )
    assert result["status"] == "completed", result["answer"]
    assert result["evidence"]["reconciliation"]["passed"]
    assert result["chart"]["status"] == "success"
    assert {item["format"] for item in result["artifacts"]} == {"xlsx", "pdf"}
    assert len(requests) == 1
    assert [item["step"] for item in result["task_progress"]][2:] == [
        "query_data",
        "query_data",
        "query_data",
        "query_data",
        "analyze_metric_change",
        "create_chart",
        "export_report",
        "export_report",
    ]


def test_model_clarification_does_not_discard_verified_year_context(
    provider_transport, local_client
):
    replies, _ = provider_transport
    replies.extend(
        [
            {
                "task_type": "simple_query",
                "time_range": {"start": "2023-07-01", "end": "2023-08-01"},
            },
            {"task_type": "clarify"},
            {},
            {"task_type": "clarify"},
            {},
            {"task_type": "clarify"},
            {},
        ]
    )
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "七月份各州卖了多少钱？")
    assert "哪一年" in first["answer"] and first["evidence"] is None
    empty = _ask(local_client, owner, token, "2012年的")
    assert empty["table"]["rows"] == []
    corrected = _ask(local_client, owner, token, "2018年的")
    assert corrected["table"]["rows"] == [["SP", "90.90"]]
    follow_up = _ask(local_client, owner, token, "只看SP州，改成已送达订单数")
    assert follow_up["evidence"]["metric_id"] == "completed_order_count"
    assert follow_up["evidence"]["time_ranges"] == [PLAN["time_range"]]
    assert follow_up["table"]["rows"] == [["SP", 1]]


def test_model_default_desc_sort_and_state_replacement(provider_transport, local_client):
    replies, _ = provider_transport
    replies.extend(
        [
            SIMPLE_SCOPE,
            PLAN
            | {
                "dimensions": ["customer_state"],
                "order_by": [{"field": "item_sales_amount", "direction": "desc"}],
            },
            {"task_type": "simple_query", "context_mode": "follow_up"},
            {
                "filters": [{"field": "customer_state", "operator": "eq", "value": "SP"}],
                "dimensions": ["product_category"],
            },
            {"task_type": "simple_query", "context_mode": "follow_up"},
            {
                "filters": [{"field": "customer_state", "operator": "eq", "value": "RJ"}],
                "dimensions": ["product_category"],
            },
        ]
    )
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "2018年7月各州销售额")
    assert first["status"] == "completed", first["answer"]
    assert first["table"]["rows"] == [["SP", "90.90"]]

    second = _ask(local_client, owner, token, "其中SP州各商品类目的销售额")
    assert second["status"] == "completed", second["answer"]

    third = _ask(local_client, owner, token, "把SP州换成RJ州")
    assert third["status"] == "completed", third["answer"]
    assert third["evidence"]["filters"] == [
        {"field": "customer_state", "operator": "eq", "value": "RJ"}
    ]
