import json
from contextlib import closing
from decimal import Decimal

import duckdb
import pytest

from retail_insight_agent.data import warehouse
from retail_insight_agent.data.quality import DataQualityError


def test_build_reconciles_grain_amounts_and_dates(synthetic_olist, tmp_path):
    output = tmp_path / "warehouse"
    markdown = tmp_path / "docs" / "data_profile.md"
    raw_before = {path.name: path.read_bytes() for path in synthetic_olist.iterdir()}
    profile = warehouse.build_warehouse(
        synthetic_olist, output, synthetic=True, markdown_path=markdown
    )

    assert profile == json.loads((output / "data_profile.json").read_text())
    assert profile["dataset"] == "synthetic_fixture"
    assert (
        profile["layers"]["dwd"]["fact_order_items"]
        == profile["sources"]["order_items"]["rows"]
        == 6
    )
    assert profile["item_sales_amount_brl"] == "201.00"
    assert profile["unknown_category_item_rows"] == 3
    assert profile["unmapped_product_category_rows"] == 1
    assert not any(profile["orphan_foreign_keys"].values())
    assert "synthetic_fixture" in markdown.read_text()
    assert raw_before == {
        path.name: path.read_bytes() for path in synthetic_olist.iterdir()
    }

    database = output / warehouse.DATABASE_NAME
    assert profile["database_bytes"] == database.stat().st_size
    with closing(duckdb.connect(str(database), read_only=True)) as conn:
        assert conn.execute(
            """
            SELECT SUM(item_sales_amount)
            FROM ads.ads_sales_daily WHERE order_date >= ? AND order_date < ?
        """,
            ["2018-07-01", "2018-08-01"],
        ).fetchone() == (Decimal("90.90"),)
        assert conn.execute("""
            SELECT product_category, SUM(item_sales_amount)
            FROM ads.ads_sales_by_category
            WHERE order_date >= DATE '2018-07-01' AND order_date < DATE '2018-08-01'
            GROUP BY product_category ORDER BY product_category
        """).fetchall() == [
            ("UNKNOWN", Decimal("70.70")),
            ("furniture", Decimal("20.20")),
        ]
        assert conn.execute("""
            SELECT customer_state, item_sales_amount FROM ads.ads_sales_by_state
            WHERE order_date = DATE '2018-07-01'
        """).fetchall() == [("SP", Decimal("90.90"))]
        parquet = conn.read_parquet(str(output / "ods" / "order_items.parquet"))
        assert parquet.count("*").fetchall() == [(6,)]
        assert str(parquet.types[4]) == "DECIMAL(18,2)"


def test_rebuild_is_consistent_and_keeps_previous_build_on_failure(
    synthetic_olist, tmp_path
):
    output = tmp_path / "warehouse"
    first = warehouse.build_warehouse(synthetic_olist, output, synthetic=True)
    second = warehouse.build_warehouse(synthetic_olist, output, synthetic=True)
    assert first["layers"] == second["layers"]
    assert first["item_sales_amount_brl"] == second["item_sales_amount_brl"]
    csv = synthetic_olist / "olist_orders_dataset.csv"
    csv.write_text(csv.read_text().replace("2018-08-01", "invalid"))
    before = {path: path.read_bytes() for path in output.rglob("*") if path.is_file()}
    with pytest.raises(DataQualityError, match="invalid_values"):
        warehouse.build_warehouse(synthetic_olist, output, synthetic=True)
    assert before == {
        path: path.read_bytes() for path in output.rglob("*") if path.is_file()
    }
    assert not list(output.glob(".build-*"))


def test_build_keeps_empty_sales_results(synthetic_olist, tmp_path):
    orders = synthetic_olist / "olist_orders_dataset.csv"
    orders.write_text(orders.read_text().replace("delivered", "canceled"))
    profile = warehouse.build_warehouse(
        synthetic_olist, tmp_path / "warehouse", synthetic=True
    )
    assert profile["layers"]["dwd"]["fact_order_items"] == 6
    assert set(profile["layers"]["ads"].values()) == {0}
    assert Decimal(profile["item_sales_amount_brl"]) == 0


def test_build_rejects_outputs_that_overlap_raw_files(synthetic_olist, tmp_path):
    raw_file = synthetic_olist / "olist_orders_dataset.csv"
    with pytest.raises(ValueError, match="must not replace Olist input"):
        warehouse.build_warehouse(
            synthetic_olist,
            tmp_path / "warehouse",
            synthetic=True,
            markdown_path=raw_file,
        )


def test_publish_error_restores_auxiliary_artifacts(
    synthetic_olist, tmp_path, monkeypatch
):
    output = tmp_path / "warehouse"
    markdown = tmp_path / "docs" / "data_profile.md"
    warehouse.build_warehouse(
        synthetic_olist, output, synthetic=True, markdown_path=markdown
    )
    before = {path: path.read_bytes() for path in output.rglob("*") if path.is_file()}
    before[markdown] = markdown.read_bytes()
    replace = warehouse.os.replace
    database = output / warehouse.DATABASE_NAME

    def fail_replacing_database(source, target):
        if target == database:
            raise OSError("simulated publication error")
        replace(source, target)

    monkeypatch.setattr(warehouse.os, "replace", fail_replacing_database)
    with pytest.raises(OSError, match="simulated publication error"):
        warehouse.build_warehouse(
            synthetic_olist, output, synthetic=True, markdown_path=markdown
        )
    assert all(path.read_bytes() == original for path, original in before.items())
    assert not list(output.glob(".build-*"))
