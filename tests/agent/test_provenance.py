from pathlib import Path
from types import SimpleNamespace

import pytest

from retail_insight_agent.agent.models import AgentIssue, Intent
from retail_insight_agent.agent.provenance import ground_short_query
from retail_insight_agent.agent.runtime import Turn
from retail_insight_agent.query.entities import EntityDictionary
from retail_insight_agent.query.models import QueryPlan

SALES = "item_sales_amount"
PERIOD = {"start": "2018-06-01", "end": "2018-07-01"}


def _tools():
    metric = SimpleNamespace(
        display_name="商品销售额",
        aliases=[],
        compiler_key="sum_item_price",
        default_filters={"order_status": "delivered"},
    )
    return SimpleNamespace(
        metrics={SALES: (metric, "registry.yaml")}, limits=SimpleNamespace(max_rows=500)
    )


def _dictionary():
    entities = EntityDictionary(Path("unused.duckdb"))
    entities.labels = {
        "bed_bath_table": {"bed_bath_table"},
        "cama_mesa_banho": {"bed_bath_table"},
        "床品桌浴": {"bed_bath_table"},
        "电话通信": {"telephony"},
        "家具": {"furniture_decor", "office_furniture"},
    }
    return entities


def test_category_codes_labels_ambiguity_and_missing_dictionary(tmp_path):
    entities = _dictionary()
    assert entities.categories("床品桌浴和电话通信") == [
        ("床品桌浴", "bed_bath_table"),
        ("电话通信", "telephony"),
    ]
    assert entities.categories("类目代码cama_mesa_banho") == [
        ("cama_mesa_banho", "bed_bath_table")
    ]
    with pytest.raises(ValueError, match="多个匹配"):
        entities.categories("只看家具类目")
    with pytest.raises(ValueError, match="不在字典"):
        entities.categories("类目代码fake_category")
    with pytest.raises(RuntimeError, match="不可用"):
        EntityDictionary(tmp_path / "missing.duckdb").categories("电话通信")


def test_inheritance_retains_original_source_and_records_registry_default():
    first = ground_short_query(
        Intent(task_type="simple_query", metric_id=SALES),
        Turn(message="2018年六月商品销售额", deadline=100, request_id="first"),
        _tools(),
        _dictionary(),
    )
    assert first.provenance["time_range"]["source"] == "deterministic_derived"
    assert first.provenance["default_filters"]["source"] == "system_default"
    assert first.provenance["default_filters"]["value"] == {"order_status": "delivered"}
    assert first.provenance["default_filters"]["rule"] == "registry.yaml"
    second = ground_short_query(
        Intent(task_type="simple_query", context_mode="follow_up"),
        Turn(
            message="只看 SP 州呢",
            deadline=100,
            request_id="second",
            previous=first.plan,
            previous_provenance=first.provenance,
        ),
        _tools(),
        _dictionary(),
    )
    saved = second.provenance["time_range"]
    assert saved["source"] == "inherited_context"
    assert saved["source_request_id"] == "first"
    assert saved["text_sha256"] == first.provenance["time_range"]["text_sha256"]
    assert second.plan.time_range == first.plan.time_range


def test_legacy_or_model_claimed_inheritance_is_not_evidence():
    previous = QueryPlan.model_validate({"metric_id": SALES, "time_range": PERIOD})
    intent = Intent.model_validate(
        {
            "task_type": "simple_query",
            "context_mode": "follow_up",
            "time_range": PERIOD,
        }
    )
    with pytest.raises(AgentIssue, match="日期"):
        ground_short_query(
            intent,
            Turn(message="只看 SP 州呢", deadline=100, previous=previous),
            _tools(),
            _dictionary(),
        )


def test_explicit_group_change_can_reuse_filter_without_adding_a_filter():
    intent = Intent(task_type="simple_query", context_mode="follow_up")
    first = ground_short_query(
        Intent(task_type="simple_query"),
        Turn(message="2018年六月SP州商品销售额", deadline=100, request_id="first"),
        _tools(),
        _dictionary(),
    )
    result = ground_short_query(
        intent,
        Turn(
            message="改成按州分组",
            deadline=100,
            request_id="second",
            previous=first.plan,
            previous_provenance=first.provenance,
        ),
        _tools(),
        _dictionary(),
    )
    assert result.plan.filters == first.plan.filters
    assert result.plan.dimensions == ["customer_state"]
    assert result.provenance["filter:customer_state"]["source_request_id"] == "first"
