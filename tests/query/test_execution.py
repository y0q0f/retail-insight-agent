from contextlib import closing
from decimal import Decimal
from pathlib import Path
from threading import Event

import duckdb
import pytest

from retail_insight_agent.query import QueryLimits, QueryTools, executor
from retail_insight_agent.query.models import ErrorCategory, QueryIssue

ROOT = Path(__file__).resolve().parents[2]
BASE = {
    "metric_id": "item_sales_amount",
    "time_range": {"start": "2018-07-01", "end": "2018-08-01"},
}


def test_direct_tool_returns_data_and_evidence(query_tools):
    result = query_tools.query_data(BASE)
    assert result.status == "success", result
    assert result.rows == [[Decimal("90.90")]]
    assert result.columns == ["item_sales_amount"]
    assert result.row_count == 1
    assert result.unit == "BRL"
    assert result.source_views == ["ads.ads_query_order_items"]
    assert result.executed_sql.count("?") == 3
    assert result.snapshot_id
    assert result.elapsed_ms >= 0
    assert result.default_filters == {"order_status": "delivered"}
    assert [item.field for item in result.parameters] == [
        "start",
        "end",
        "order_status",
    ]
    assert "2018-07-01" not in result.executed_sql
    assert result.model_dump(mode="json")["rows"] == [["90.90"]]


@pytest.mark.parametrize(
    ("metric", "expected"),
    [
        ("item_sales_amount", None),
        ("completed_order_count", 0),
        ("item_sales_aov", None),
    ],
)
def test_empty_scalar_retains_sql_semantics(query_tools, metric, expected):
    result = query_tools.query_data(
        BASE
        | {
            "metric_id": metric,
            "time_range": {"start": "2020-01-01", "end": "2020-02-01"},
        }
    )
    assert result.status == "empty", result
    assert result.error.category == ErrorCategory.EMPTY_RESULT
    assert result.rows == [[expected]]


def test_punctuation_is_treated_as_one_bound_value(query_tools):
    value = "O'Reilly; literal text"
    result = query_tools.query_data(
        BASE
        | {
            "dimensions": ["product_category"],
            "filters": [
                {"field": "product_category", "operator": "eq", "value": value}
            ],
        }
    )
    assert result.status == "empty"
    assert result.rows == []
    assert value not in result.executed_sql


@pytest.mark.parametrize(
    ("limits", "changes", "category"),
    [
        (
            QueryLimits(max_rows=1),
            {"dimensions": ["seller_id"]},
            ErrorCategory.RESOURCE_LIMIT,
        ),
        (QueryLimits(max_result_bytes=3), {}, ErrorCategory.RESOURCE_LIMIT),
        (QueryLimits(timeout_seconds=0.000001), {}, ErrorCategory.TIMEOUT),
    ],
)
def test_runtime_bounds(query_warehouse, limits, changes, category):
    result = QueryTools(query_warehouse, ROOT, limits=limits).query_data(BASE | changes)
    assert result.status == "error"
    assert result.error.category == category


def test_timeout_interrupts_active_query(query_tools, monkeypatch):
    interrupted = Event()

    class ControlledConnection:
        def execute(self, statement, values):
            assert interrupted.wait(timeout=2)
            raise duckdb.InterruptException("fixture interrupted")

        def interrupt(self):
            interrupted.set()

        def close(self):
            pass

    monkeypatch.setattr(executor, "_check_view", lambda connection: None)
    monkeypatch.setattr(
        executor.duckdb, "connect", lambda *args, **kwargs: ControlledConnection()
    )
    query_tools.limits = QueryLimits(timeout_seconds=0.02)
    result = query_tools.query_data(BASE)
    assert interrupted.is_set()
    assert result.error.category == ErrorCategory.TIMEOUT


def test_connection_is_readonly_and_external_access_is_disabled(query_warehouse):
    with closing(
        duckdb.connect(
            str(query_warehouse), read_only=True, config=executor.DUCKDB_SETTINGS
        )
    ) as db:
        settings = db.execute("""
            SELECT current_setting('enable_external_access'), current_setting('lock_configuration'),
                   current_setting('autoload_known_extensions'), current_setting('autoinstall_known_extensions')
        """).fetchall()
        assert settings == [(False, True, False, False)]
        with pytest.raises(duckdb.Error, match="read-only"):
            db.execute("CREATE TABLE readonly_check (value INTEGER)")


def test_changed_warehouse_requires_reopen(query_tools, query_warehouse):
    with closing(duckdb.connect(str(query_warehouse))) as connection:
        connection.execute("CREATE TABLE fixture_snapshot_change (value INTEGER)")
    result = query_tools.query_data(BASE)
    assert result.error.category == ErrorCategory.CONFIGURATION_ERROR


def test_unapproved_view_definition_cannot_be_executed(query_warehouse):
    with closing(duckdb.connect(str(query_warehouse))) as connection:
        connection.execute(
            "CREATE OR REPLACE VIEW ads.ads_query_order_items AS SELECT 1 AS fixture_value"
        )
    result = QueryTools(query_warehouse, ROOT).query_data(BASE)
    assert result.error.category == ErrorCategory.CONFIGURATION_ERROR


def test_missing_warehouse_is_a_configuration_error(tmp_path):
    with pytest.raises(QueryIssue) as caught:
        QueryTools(tmp_path / "missing.duckdb", ROOT)
    assert caught.value.category == ErrorCategory.CONFIGURATION_ERROR


def test_metric_definition_is_independent_of_planner(query_tools):
    result = query_tools.get_metric_definition("item_sales_aov")
    assert result.status == "success"
    assert result.definition.unit == "BRL/order"
    assert result.definition.default_filters == {"order_status": "delivered"}
    assert result.definition.source_paths[0] == "config/metrics/item_sales_aov.yaml"
    assert (
        query_tools.get_metric_definition("missing").error.category
        == ErrorCategory.UNKNOWN_METRIC
    )
