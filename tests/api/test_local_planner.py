from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_application import create, submit, wait_for

from retail_insight_agent.api.main import app
from retail_insight_agent.api.multistep import _common_annual_coverage
from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.delivery.artifacts import ArtifactStore
from retail_insight_agent.query.language import comparison_periods
from retail_insight_agent.query.models import TimeRange
from retail_insight_agent.query.views import install_query_view
from retail_insight_agent.semantic.indexer import rebuild_index

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def local_client(synthetic_olist, tmp_path, monkeypatch):
    out = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, out, synthetic=True)
    database = out / DATABASE_NAME
    install_query_view(database)
    index = tmp_path / "index"
    rebuild_index(database, ROOT, index)
    monkeypatch.setenv("RETAIL_DATABASE", str(database))
    monkeypatch.setenv("RETAIL_INDEX_DIR", str(index))
    monkeypatch.setenv("RETAIL_CHECKPOINT", str(tmp_path / "checkpoint.sqlite"))
    monkeypatch.setattr(
        "retail_insight_agent.api.main.ArtifactStore", lambda _: ArtifactStore(tmp_path)
    )
    with TestClient(app) as client:
        yield client


def _ask(client, owner, token, question):
    return wait_for(client, owner, token, submit(client, owner, token, question))


def test_customer_count_can_resume_with_coverage_and_keeps_unique_buyers(local_client):
    owner, token = create(local_client)
    initial = _ask(local_client, owner, token, "帮我查询各州客户数量")
    assert initial["status"] == "needs_clarification"
    assert "查询时间" in initial["answer"]
    grouped = _ask(local_client, owner, token, "所有年份")
    assert grouped["status"] == "completed"
    assert grouped["table"] == {
        "columns": ["customer_state", "completed_customer_count"],
        "rows": [["RJ", 1], ["SP", 1]],
    }
    assert "DISTINCT" in grouped["evidence"]["queries"][0]["sql"]
    assert "customer_unique_id" in grouped["evidence"]["queries"][0]["sql"]
    assert "已送达" in grouped["answer"]
    compare = _ask(local_client, owner, token, "查询2018年7月各州买家数量")
    assert compare["table"]["rows"] == [["SP", 1]]


def test_registered_customers_not_confused_with_buyers(local_client):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "帮我查询所有年份各州注册客户数量")
    assert result["status"] == "needs_clarification"
    assert "没有注册账户" in result["answer"]
    assert result["evidence"] is None
    assert all(step["step"] != "query_data" for step in result["task_progress"])


@pytest.mark.parametrize("replies", [("2018年7月",), ("七月", "2018年的")])
def test_pending_period_keeps_metric_and_grouping(local_client, replies):
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "查询各州的商品销售额")
    assert first["status"] == "needs_clarification"
    assert first["evidence"] is None
    graph = local_client.app.state.sessions.agent.graph
    config = {"configurable": {"thread_id": owner}}
    saved = graph.get_state(config).values["conversation_pending_scope"]
    assert saved["plan"]["metric_id"] == "item_sales_amount"
    assert saved["plan"]["dimensions"] == ["customer_state"]
    assert saved["plan"]["time_range"] is None
    for fragment in replies[:-1]:
        partial = _ask(local_client, owner, token, fragment)
        assert partial["status"] == "needs_clarification"
        assert partial["evidence"] is None
        assert "哪一年" in partial["answer"]
    result = _ask(local_client, owner, token, replies[-1])
    assert result["status"] == "completed"
    assert result["table"]["rows"] == [["SP", "90.90"]]
    assert graph.get_state(config).values["conversation_pending_scope"] is None


@pytest.mark.parametrize(
    "wording", ["各个月的销售额", "每个月卖了多少钱", "逐月统计商品销售额"]
)
def test_monthly_intent_is_not_a_year_total(local_client, wording):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, f"2018年{wording}")
    assert result["status"] == "completed"
    assert result["table"]["columns"] == ["order_month", "item_sales_amount"]


@pytest.mark.parametrize(
    "wording",
    ["各年份的销售额", "各个年份的销售额", "每一个年度卖了多少钱", "不同年份的销售额"],
)
def test_yearly_grain_uses_data_coverage_for_equivalent_wordings(local_client, wording):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, f"查询一下{wording}")
    assert result["status"] == "completed"
    assert result["table"]["columns"] == ["order_year", "item_sales_amount"]
    assert result["table"]["rows"] == [["2018", "201.00"]]


def test_yearly_grain_respects_explicit_range_and_business_dimension(local_client):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "查询2017年至2018年各个年份各州的销售额")
    assert result["status"] == "completed"
    assert result["table"]["columns"] == [
        "order_year",
        "customer_state",
        "item_sales_amount",
    ]
    assert result["evidence"]["time_ranges"] == [
        {"start": "2017-01-01", "end": "2019-01-01"}
    ]

    total = _ask(local_client, owner, token, "查询所有年份的商品销售总额")
    assert total["status"] == "completed"
    assert total["table"]["columns"] == ["item_sales_amount"]


def test_monthly_request_does_not_drop_an_explicit_business_dimension(local_client):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "2018年每个月各州的销售额")
    assert result["status"] == "needs_clarification"
    assert result["evidence"] is None
    assert all(step["step"] != "query_data" for step in result["task_progress"])


def test_product_grain_and_all_years_clarification(local_client):
    owner, token = create(local_client)
    for question, clue in [
        ("帮我统计各个商品销售额", "查询时间"),
        ("帮我统计所有年份各个商品销售额", "单品编号"),
        ("帮我统计各个商品销售额", "查询时间"),
        ("所有年份的", "单品编号"),
    ]:
        reply = _ask(local_client, owner, token, question)
        assert reply["status"] == "needs_clarification"
        assert clue in reply["answer"]
        assert reply["evidence"] is None
        assert all(step["step"] != "query_data" for step in reply["task_progress"])
    grouped = _ask(local_client, owner, token, "按商品类目")
    assert grouped["status"] == "completed"
    assert grouped["table"]["columns"] == ["product_category", "item_sales_amount"]
    assert grouped["evidence"]["time_ranges"][0]["start"] == "2018-06-30"


def test_all_years_reply_preserves_explicit_breakdown_and_filter(local_client):
    owner, token = create(local_client)
    prompt = "SP 州各商品类目的商品销售额，按商品销售额降序"
    first = _ask(local_client, owner, token, prompt)
    assert first["status"] == "needs_clarification"
    result = _ask(local_client, owner, token, "全部年份的")
    explicit = _ask(local_client, owner, token, f"{prompt}，所有年份")
    assert result["status"] == "completed"
    assert result["table"] == explicit["table"]
    assert result["table"]["columns"] == ["product_category", "item_sales_amount"]
    assert result["evidence"]["filters"][0]["value"] == "SP"


@pytest.mark.parametrize(
    "phrasing",
    [
        "各州商品销售额",
        "各个州商品销售额",
        "每一个买家州的商品销售额",
        "不同州的商品销售额",
        "以买家州为维度统计商品销售额",
        "分州汇总商品销售额",
    ],
)
def test_state_breakdown_uses_same_grain_across_phrasings(local_client, phrasing):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, f"查询 2018 年 7 月{phrasing}")
    assert result["status"] == "completed"
    assert result["table"]["columns"] == ["customer_state", "item_sales_amount"]
    assert result["table"]["rows"] == [["SP", "90.90"]]


@pytest.mark.parametrize(
    ("phrasing", "columns"),
    [
        ("各个州和各个商品分类的商品销售额", ["customer_state", "product_category"]),
        ("逐个卖家的商品销售额", ["seller_id"]),
        ("各个渠道的商品销售额", []),
        ("按渠道的商品销售额", []),
        ("按州和渠道拆分商品销售额", []),
        ("把商品销售额按渠道拆分", []),
        ("商品销售总额，不分组", []),
    ],
)
def test_explicit_grain_is_respected(local_client, phrasing, columns):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, f"查询 2018 年 7 月{phrasing}")
    if not columns and "渠道" in phrasing:
        assert result["status"] == "needs_clarification"
        assert "维度" in result["answer"]
        assert result["evidence"] is None
        assert all(step["step"] != "query_data" for step in result["task_progress"])
    else:
        assert result["status"] == "completed"
        assert result["table"]["columns"] == [*columns, "item_sales_amount"]


def test_separate_periods_never_merge_into_a_single_sum(local_client):
    owner, token = create(local_client)
    result = _ask(
        local_client, owner, token, "2018年二季度和三季度的销售额各自是多少？"
    )
    assert result["status"] == "completed"
    assert [item["table"]["rows"] for item in result["sections"]] == [
        [["10.10"]],
        [["190.90"]],
    ]
    assert [
        item["evidence"]["time_ranges"][0]["start"] for item in result["sections"]
    ] == ["2018-04-01", "2018-07-01"]


def test_explicitly_combined_category_totals_are_not_grouped(local_client):
    owner, token = create(local_client)
    result = _ask(
        local_client,
        owner,
        token,
        "2018年7月类目代码 furniture 一共贡献了多少销售额？不用按类目拆分。",
    )
    assert result["status"] == "completed"
    assert result["table"]["columns"] == ["item_sales_amount"]
    assert result["evidence"]["filters"] == [
        {"field": "product_category", "operator": "eq", "value": "furniture"}
    ]


def test_annual_yoy_aligns_and_rejects_disjoint_coverage():
    coverage = TimeRange(start="2016-09-15", end="2018-08-30")
    similar = comparison_periods("比较2017年和2018年的销售额")
    assert [
        item.model_dump(mode="json")
        for item in _common_annual_coverage(similar, coverage)
    ] == [
        {"start": "2017-01-01", "end": "2017-08-30"},
        {"start": "2018-01-01", "end": "2018-08-30"},
    ]
    different = comparison_periods("比较2016年和2018年的销售额")
    with pytest.raises(ValueError, match="没有共同覆盖"):
        _common_annual_coverage(different, coverage)


def test_analysis_follow_up_keeps_dates_filters_and_export_source(local_client):
    owner, token = create(local_client)
    initial = _ask(local_client, owner, token, "对比2018年六月和七月 SP 州的销售额")
    refined = _ask(local_client, owner, token, "再按商品类目拆解一下增长贡献")
    assert refined["status"] == "completed"
    assert refined["evidence"]["reconciliation"]["passed"]
    for key in ("time_ranges", "filters"):
        assert refined["evidence"][key] == initial["evidence"][key]
    exported = _ask(
        local_client, owner, token, "把刚才的分析整理成 PDF，同时导出 Excel 明细"
    )
    assert exported["status"] == "completed"
    assert exported["table"] == refined["table"]
    assert {item["format"] for item in exported["artifacts"]} == {"pdf", "xlsx"}
    for artifact in exported["artifacts"]:
        download = local_client.get(
            artifact["download_url"], params={"session_id": owner}, headers=token
        )
        assert download.status_code == 200
    explicit_month = _ask(
        local_client, owner, token, "再按商品类目拆解一下 2018 年 8 月的增长贡献"
    )
    assert explicit_month["status"] == "needs_clarification"
    assert explicit_month["evidence"] is None


def test_calendar_period_changes_keep_metric_and_state(local_client):
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "2018 年全年 SP 州的商品销售额")
    assert first["evidence"]["time_ranges"] == [
        {"start": "2018-01-01", "end": "2019-01-01"}
    ]
    quarter = _ask(local_client, owner, token, "换成第三季度")
    assert quarter["status"] == "completed"
    assert quarter["evidence"]["time_ranges"] == [
        {"start": "2018-07-01", "end": "2018-10-01"}
    ]
    assert quarter["evidence"]["filters"] == first["evidence"]["filters"]
    assert quarter["evidence"]["metric_id"] == first["evidence"]["metric_id"]
    assert first["table"]["rows"] == [["101.00"]]
    assert quarter["table"]["rows"] == [["90.90"]]


def test_compare_two_quarters_without_repeating_year(local_client):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "对比2018年第二季度和第三季度的销售额")
    assert result["status"] == "completed"
    assert result["evidence"]["time_ranges"] == [
        {"start": "2018-04-01", "end": "2018-07-01"},
        {"start": "2018-07-01", "end": "2018-10-01"},
    ]


def test_bare_quarter_cannot_inherit_from_another_session(local_client):
    owner, token = create(local_client)
    other, other_token = create(local_client)
    assert (
        _ask(local_client, owner, token, "2018年全年 SP 州的销售额")["status"]
        == "completed"
    )
    result = _ask(local_client, other, other_token, "查询第三季度的销售额")
    assert result["status"] == "needs_clarification"
    assert "年份" in result["answer"]
    assert result["evidence"] is None
    resolved = _ask(local_client, other, other_token, "2018年的")
    assert resolved["status"] == "completed"
    assert resolved["evidence"]["time_ranges"] == [
        {"start": "2018-07-01", "end": "2018-10-01"}
    ]


def test_typed_state_query_and_category_follow_up(local_client):
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "查询 2018 年 7 月各州的商品销售额")
    assert first["status"] == "completed"
    assert first["table"]["rows"] == [["SP", "90.90"]]
    assert first["evidence"]["queries"][0]["source_views"] == [
        "ads.ads_query_order_items"
    ]
    second = _ask(local_client, owner, token, "SP 州的类目销售额呢")
    assert second["status"] == "completed"
    assert second["table"]["columns"] == ["product_category", "item_sales_amount"]
    assert second["evidence"]["time_ranges"] == [
        {"start": "2018-07-01", "end": "2018-08-01"}
    ]
    assert second["evidence"]["filters"] == [
        {"field": "customer_state", "operator": "eq", "value": "SP"}
    ]
    third = _ask(local_client, owner, token, "查看2018年八月份各州的销售额分别是？")
    assert third["table"]["rows"] == [["RJ", "100.00"]]


@pytest.mark.parametrize(
    ("question", "clue"),
    [
        ("七月份各州的销售额分别是？", "哪一年"),
        ("查询 2018 年 13 月各州的商品销售额", "有效"),
        ("SP 州的类目销售额呢", "继承"),
        ("XX 州的类目销售额呢", "缩写"),
    ],
)
def test_typed_queries_clarify_without_querying(local_client, question, clue):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, question)
    assert result["status"] == "needs_clarification"
    assert clue in result["answer"]
    assert not result["evidence"]
    assert all(step["step"] != "query_data" for step in result["task_progress"])


def test_year_reply_can_correct_an_empty_result_in_the_same_session(local_client):
    owner, token = create(local_client)
    other, other_token = create(local_client)
    question = "七月份各州的销售额分别是？"
    assert _ask(local_client, owner, token, question)["status"] == "needs_clarification"
    assert _ask(local_client, other, other_token, "2012年的")["evidence"] is None
    july_2012 = _ask(local_client, owner, token, "2012年的")
    assert july_2012["status"] == "completed"
    assert july_2012["table"]["rows"] == []
    assert july_2012["evidence"]["time_ranges"] == [
        {"start": "2012-07-01", "end": "2012-08-01"}
    ]
    assert any(step["step"] == "query_data" for step in july_2012["task_progress"])
    history = local_client.get(f"/sessions/{owner}/history", headers=token).json()
    assert history[-1]["message"] == "2012年的"

    july_2018 = _ask(local_client, owner, token, "2018年的")
    assert july_2018["status"] == "completed"
    assert july_2018["table"]["rows"] == [["SP", "90.90"]]
    assert july_2018["evidence"]["time_ranges"] == [
        {"start": "2018-07-01", "end": "2018-08-01"}
    ]
    history = local_client.get(f"/sessions/{owner}/history", headers=token).json()
    assert [turn["message"] for turn in history] == [question, "2012年的", "2018年的"]

    total = _ask(local_client, owner, token, "2018 年 7 月的商品销售额是多少？")
    assert total["status"] == "completed"
    assert total["table"] == {"columns": ["item_sales_amount"], "rows": [["90.90"]]}
    assert total["evidence"]["filters"] == []
    assert total["evidence"]["queries"][0]["dimensions"] == []
    assert total["evidence"]["time_ranges"] == july_2018["evidence"]["time_ranges"]

    corrected_total = _ask(local_client, owner, token, "2012年")
    assert corrected_total["evidence"]["queries"][0]["dimensions"] == []
    assert corrected_total["table"]["rows"] == [[None]]
    august_total = _ask(
        local_client, owner, token, "查看2018年八月份全国的商品总销售额"
    )
    assert august_total["table"]["rows"] == [["100.00"]]
    assert (
        _ask(local_client, owner, token, "商品销售额包含运费吗")["status"]
        == "completed"
    )
    assert _ask(local_client, owner, token, "2018年的")["evidence"] is None


@pytest.mark.parametrize(
    ("question", "metric", "rows"),
    [
        ("能看看2018年7月共送达多少笔订单吗？", "completed_order_count", [[1]]),
        ("2018年7月平均每单商品金额，RJ 州是多少？", "item_sales_aov", [[None]]),
        (
            "2018年7月 SP 州商品销售额最低的两个类目",
            "item_sales_amount",
            [["furniture", "20.20"], ["UNKNOWN", "70.70"]],
        ),
        ("2018年七月除了 RJ 州，销售金额是多少？", "item_sales_amount", [["90.90"]]),
        ("2018年7月1日的商品销售额是多少？", "item_sales_amount", [["90.90"]]),
    ],
)
def test_composed_metric_dates_and_rank_end_to_end(
    local_client, question, metric, rows
):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, question)
    assert result["status"] == "completed", result["answer"]
    assert result["evidence"]["metric_id"] == metric
    assert result["table"]["rows"] == rows


@pytest.mark.parametrize(
    ("question", "clue"),
    [
        ("七月份各州卖了多少钱？", "哪一年"),
        ("2020年2月30日的销售额", "有效"),
        ("2018年7月按付款方式看销售额", "付款方式"),
        ("2018年7月只看神秘类目的销售额", "类目"),
        ("2018年7月销售额前501名卖家", "上限"),
        ("2018年7月按日期列出每天销售额", "日期分组"),
        ("2018年7月所有订单的订单量", "已送达"),
        ("2018年7月销售总额与已送达订单数各是多少？", "单指标"),
        ("2018年7月 SP 州的销售额变化，有哪些类目抵消下滑？", "多期"),
        ("查从2018年七月一日零点到同一时刻的销售额", "开始日期"),
    ],
)
def test_unsupported_or_missing_slots_do_not_query(local_client, question, clue):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, question)
    assert result["status"] == "needs_clarification"
    assert clue in result["answer"]
    assert result["evidence"] is None
    assert all(step["step"] != "query_data" for step in result["task_progress"])


def test_rank_operation_applies_limit_to_cross_dimension_query(local_client):
    owner, token = create(local_client)
    result = _ask(
        local_client,
        owner,
        token,
        "2018年七月 SP 和 RJ 按买家州和卖家分别看客单价，取最高十组。",
    )
    assert result["status"] == "completed", result["answer"]
    evidence = result["evidence"]
    assert evidence["filters"] == [
        {"field": "customer_state", "operator": "in", "value": ["SP", "RJ"]}
    ]
    assert evidence["queries"][0]["dimensions"] == ["customer_state", "seller_id"]
    assert "LIMIT 10" in evidence["queries"][0]["sql"]


@pytest.mark.parametrize(
    ("regions", "order"), [("SP 和 RJ", ["SP", "RJ"]), ("RJ 和 SP", ["RJ", "SP"])]
)
def test_separate_state_totals(local_client, regions, order):
    owner, token = create(local_client)
    result = _ask(
        local_client,
        owner,
        token,
        f"2018年八月 {regions} 州各卖了多少钱，分别给我数字。",
    )
    assert result["status"] == "completed", result["answer"]
    assert [
        item["evidence"]["filters"][0]["value"] for item in result["sections"]
    ] == order
    assert {
        item["evidence"]["filters"][0]["value"]: item["table"]["rows"]
        for item in result["sections"]
    } == {"SP": [[None]], "RJ": [["100.00"]]}
    assert all(
        item["table"]["columns"] == ["item_sales_amount"] for item in result["sections"]
    )
    assert all(state in result["answer"] for state in order)


def test_two_period_contribution_and_report(local_client):
    owner, token = create(local_client)
    result = _ask(
        local_client,
        owner,
        token,
        "对比2018年六月和七月 SP州的销售额，按商品类目拆解贡献，画柱状图并导出Excel和PDF。",
    )
    assert result["status"] == "completed", result["answer"]
    assert result["sections"][0]["headline"]["delta"] == "80.80"
    assert result["evidence"]["reconciliation"]["passed"]
    assert result["chart"]["y_field"] == "delta"
    assert [
        step["step"]
        for step in result["task_progress"]
        if step["step"]
        in {"query_data", "analyze_metric_change", "create_chart", "export_report"}
    ] == [
        "query_data",
        "query_data",
        "query_data",
        "query_data",
        "analyze_metric_change",
        "create_chart",
        "export_report",
        "export_report",
    ]
    for artifact in result["artifacts"]:
        downloaded = local_client.get(
            f"/artifacts/{artifact['artifact_id']}",
            params={"session_id": owner},
            headers=token,
        )
        assert downloaded.status_code == 200
        assert downloaded.content.startswith(
            b"PK" if artifact["format"] == "xlsx" else b"%PDF"
        )
    assert len(result["artifacts"]) == 2


def test_bounded_total_comparison_and_exports(local_client):
    owner, token = create(local_client)
    result = _ask(local_client, owner, token, "对比2018年六月和七月的销售额并导出")
    assert result["status"] == "completed", result["answer"]
    assert result["sections"][0]["headline"]["delta"] == "80.80"
    assert len(result["artifacts"]) == 2
    assert [step["step"] for step in result["task_progress"]].count("query_data") == 2


def test_nonadditive_contribution_runs_only_two_totals(local_client):
    owner, token = create(local_client)
    result = _ask(
        local_client, owner, token, "2018年六月到七月按商品类目拆解商品客单价变化。"
    )
    assert result["status"] == "completed", result["answer"]
    assert result["evidence"]["contribution_status"] == "unsupported"
    assert len(result["evidence"]["queries"]) == 2


def test_patches_preserve_state_and_session_boundaries(local_client):
    owner, token = create(local_client)
    other, other_token = create(local_client)
    result = _ask(
        local_client, owner, token, "2018年七月 SP 州销售额最高的十个商品类目"
    )
    assert result["status"] == "completed", result["answer"]
    for question, count in [("只看前一名", 1), ("只看前两名", 2)]:
        result = _ask(local_client, owner, token, question)
        assert len(result["table"]["rows"]) == count
        assert f"LIMIT {count}" in result["evidence"]["queries"][0]["sql"]
    assert (
        _ask(local_client, owner, token, "刚才那个")["status"] == "needs_clarification"
    )
    assert _ask(local_client, other, other_token, "换成商品类目")["evidence"] is None
    result = _ask(local_client, owner, token, "换成按卖家拆分")
    assert result["evidence"]["queries"][0]["dimensions"] == ["seller_id"]
    result = _ask(local_client, owner, token, "取消地区限制")
    assert result["evidence"]["filters"] == []
    result = _ask(local_client, owner, token, "换成八月，其他条件保持")
    assert result["evidence"]["time_ranges"][0]["start"] == "2018-08-01"
    assert result["table"]["rows"][0][1] == "100.00"
    result = _ask(local_client, owner, token, "重新查全部")
    assert "LIMIT 2" not in result["evidence"]["queries"][0]["sql"]
    assert _ask(local_client, owner, token, "重新开始")["status"] == "completed"
    assert _ask(local_client, owner, token, "换成商品类目")["evidence"] is None


def test_clear_region_preserves_other_filters(local_client):
    owner, token = create(local_client)
    initial = _ask(
        local_client, owner, token, "2018年七月 SP州类目代码furniture的销售额。"
    )
    assert initial["status"] == "completed", initial["answer"]
    cleared = _ask(local_client, owner, token, "取消州的限制")
    assert cleared["evidence"]["filters"] == [
        {"field": "product_category", "operator": "eq", "value": "furniture"}
    ]


def test_context_multiple_states_remain_distinct(local_client):
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "2018年八月全国的商品销售额")
    assert first["status"] == "completed"
    result = _ask(local_client, owner, token, "再看 SP 和 RJ 两个州，分别比较")
    assert result["status"] == "completed", result["answer"]
    assert result["evidence"]["filters"] == [
        {"field": "customer_state", "operator": "in", "value": ["SP", "RJ"]}
    ]
    assert result["evidence"]["queries"][0]["dimensions"] == ["customer_state"]
    assert result["table"]["rows"] == [["RJ", "100.00"]]


def test_failed_first_turn_does_not_seed_context(local_client):
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "2018年13月 SP州商品销售额")
    assert first["status"] == "needs_clarification"
    result = _ask(local_client, owner, token, "换成商品类目")
    assert result["status"] == "needs_clarification"
    assert result["evidence"] is None
    assert "没有可继承" in result["answer"]


def test_category_prefix_filter_and_unrecognized_category_guard(local_client):
    owner, token = create(local_client)
    filtered = _ask(local_client, owner, token, "2018年7月furniture类目的销售额是多少？")
    assert filtered["status"] == "completed", filtered["answer"]
    assert filtered["table"]["rows"] == [["20.20"]]
    assert filtered["evidence"]["filters"] == [
        {"field": "product_category", "operator": "eq", "value": "furniture"}
    ]

    unrecognized = _ask(
        local_client, owner, token, "2018年7月火星产品类目的销售额是多少？"
    )
    assert unrecognized["status"] == "needs_clarification"
    assert "类目" in unrecognized["answer"]
    assert unrecognized["evidence"] is None
    assert all(step["step"] != "query_data" for step in unrecognized["task_progress"])


def test_natural_language_drill_switch_replace_sort_and_compare(local_client):
    owner, token = create(local_client)
    first = _ask(local_client, owner, token, "2018年7月各州商品销售额")
    assert first["status"] == "completed"

    drill = _ask(local_client, owner, token, "其中SP州哪个商品类目卖得最好？")
    assert drill["status"] == "completed", drill["answer"]
    assert drill["table"]["rows"] == [["UNKNOWN", "70.70"]]
    assert drill["evidence"]["filters"] == [
        {"field": "customer_state", "operator": "eq", "value": "SP"}
    ]

    metric_switch = _ask(local_client, owner, token, "那客单价呢？")
    assert metric_switch["status"] == "completed", metric_switch["answer"]
    assert metric_switch["evidence"]["metric_id"] == "item_sales_aov"
    assert metric_switch["evidence"]["queries"][0]["dimensions"] == [
        "product_category"
    ]

    replaced = _ask(local_client, owner, token, "把SP州换成RJ州")
    assert replaced["status"] == "completed", replaced["answer"]
    assert replaced["evidence"]["filters"] == [
        {"field": "customer_state", "operator": "eq", "value": "RJ"}
    ]

    compared = _ask(local_client, owner, token, "和6月比呢？")
    assert compared["status"] == "completed", compared["answer"]
    assert compared["evidence"]["time_ranges"] == [
        {"start": "2018-06-01", "end": "2018-07-01"},
        {"start": "2018-07-01", "end": "2018-08-01"},
    ]


def test_ordinal_entity_reference_definition_interleave_and_sort(local_client):
    owner, token = create(local_client)
    top_cats = _ask(local_client, owner, token, "2018年7月卖得最好的前2个类目是什么？")
    assert top_cats["status"] == "completed", top_cats["answer"]
    assert top_cats["table"]["rows"] == [["UNKNOWN", "70.70"], ["furniture", "20.20"]]

    top_state = _ask(local_client, owner, token, "第一名那个类目，哪个州买得最多？")
    assert top_state["status"] == "completed", top_state["answer"]
    assert top_state["evidence"]["filters"] == [
        {"field": "product_category", "operator": "eq", "value": "UNKNOWN"}
    ]
    assert top_state["table"]["rows"] == [["SP", "70.70"]]

    definition = _ask(local_client, owner, token, "包含运费吗？")
    assert definition["status"] == "completed", definition["answer"]
    assert "运费" in definition["answer"]
    assert definition["evidence"] is None

    orders = _ask(local_client, owner, token, "再按订单数看看")
    assert orders["status"] == "completed", orders["answer"]
    assert orders["evidence"]["metric_id"] == "completed_order_count"
    assert orders["evidence"]["filters"] == [
        {"field": "product_category", "operator": "eq", "value": "UNKNOWN"}
    ]

    asc = _ask(local_client, owner, token, "升序排列")
    assert asc["status"] == "completed", asc["answer"]
    assert "ASC" in asc["evidence"]["queries"][0]["sql"]


def test_analysis_followups_without_prefix_and_region_change(local_client):
    owner, token = create(local_client)
    initial = _ask(local_client, owner, token, "对比2018年6月和7月SP州销售额")
    assert initial["status"] == "completed", initial["answer"]

    breakdown = _ask(local_client, owner, token, "按商品类目拆解贡献")
    assert breakdown["status"] == "completed", breakdown["answer"]
    assert breakdown["evidence"]["reconciliation"]["passed"]

    rj = _ask(local_client, owner, token, "那RJ州呢？")
    assert rj["status"] == "completed", rj["answer"]
    assert rj["evidence"]["filters"] == [
        {"field": "customer_state", "operator": "eq", "value": "RJ"}
    ]


def test_relative_time_and_product_grain_boundaries(local_client):
    owner, token = create(local_client)
    relative = _ask(local_client, owner, token, "今年7月各州销售额是多少？")
    assert relative["status"] == "needs_clarification"
    assert "2016-09-15" in relative["answer"]
    assert relative["evidence"] is None

    product_grain = _ask(local_client, owner, token, "2018年7月销售额最高的商品是哪款？")
    assert product_grain["status"] == "needs_clarification"
    assert "单品" in product_grain["answer"]
    assert product_grain["evidence"] is None

    assert (
        _ask(local_client, owner, token, "2018年7月各商品类目销售额")["status"]
        == "completed"
    )
    incompatible = _ask(local_client, owner, token, "那买家数呢？")
    assert incompatible["status"] == "needs_clarification"
    assert "不支持" in incompatible["answer"]
    assert incompatible["evidence"] is None

    fresh_owner, fresh_token = create(local_client)
    no_date = _ask(local_client, fresh_owner, fresh_token, "查询已售商品数")
    assert no_date["status"] == "needs_clarification"
    assert "时间" in no_date["answer"] or "日期" in no_date["answer"]
    assert no_date["evidence"] is None

    item_grain = _ask(local_client, fresh_owner, fresh_token, "2018年6月各商品的已售商品数")
    assert item_grain["status"] == "needs_clarification"
    assert "单品" in item_grain["answer"]
    assert item_grain["evidence"] is None


@pytest.mark.parametrize(
    ("question", "expected_metric", "expected_dimension"),
    [
        ("2018年7月各买家州运费总额", "freight_amount", "customer_state"),
        ("2018年7月含运费成交额是多少", "gross_gmv", None),
        ("2018年7月各买家州运费占比", "freight_ratio", "customer_state"),
        ("2018年7月单均运费是多少", "freight_per_order", None),
        ("2018年7月已售商品件数是多少", "sold_item_count", None),
        ("查询2018年6月已售商品数", "sold_item_count", None),
        ("2018年7月各买家州售出商品数", "sold_item_count", "customer_state"),
        ("2018年7月各买家州取消订单数", "canceled_order_count", "customer_state"),
        ("2018年7月按卖家州看商品销售额", "item_sales_amount", "seller_state"),
    ],
)
def test_expanded_retail_metrics_and_seller_state(
    local_client, question, expected_metric, expected_dimension
):
    owner, token = create(local_client)
    res = _ask(local_client, owner, token, question)
    assert res["status"] == "completed", res["answer"]
    assert res["evidence"]["metric_id"] == expected_metric
    if expected_dimension:
        assert res["evidence"]["queries"][0]["dimensions"] == [expected_dimension]


def test_dashboard_and_session_meta_store(synthetic_olist, tmp_path):
    from retail_insight_agent.api.dashboard import build_dashboard
    from retail_insight_agent.api.session_store import SessionMetaStore
    from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
    from retail_insight_agent.query.views import install_query_view

    out = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, out, synthetic=True)
    db = out / DATABASE_NAME
    install_query_view(db)
    dash = build_dashboard(db)
    assert dash["status"] == "ready"
    assert len(dash["kpis"]) == 4
    assert dash["trend"]["months"]

    store = SessionMetaStore(tmp_path / "sessions_meta.sqlite")
    store.save_session("s1" * 16, "tok1", "初始会话", [])
    store.rename_session("s1" * 16, "SP 州专项分析")
    rows = store.load_all()
    assert len(rows) == 1
    assert rows[0]["title"] == "SP 州专项分析"
    store.delete_session("s1" * 16)
    assert store.load_all() == []
