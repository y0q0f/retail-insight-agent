from decimal import Decimal

import duckdb
import pytest

from retail_insight_agent.evaluation.reference import (
    ReferenceQuery,
    execute_reference,
    fingerprint,
    reference_change,
)


@pytest.fixture
def ods_database(tmp_path):
    path = tmp_path / "synthetic_ods.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("""
            CREATE SCHEMA ods;
            CREATE TABLE ods.orders (order_id VARCHAR, order_status VARCHAR,
                                     order_purchase_timestamp TIMESTAMP);
            INSERT INTO ods.orders VALUES
                ('a', 'delivered', '2018-07-01'),
                ('b', 'delivered', '2018-08-01'),
                ('c', 'canceled', '2018-07-02');
            CREATE TABLE ods.order_items (order_id VARCHAR, price DECIMAL(18,2));
            INSERT INTO ods.order_items VALUES ('a', 10), ('a', 20), ('b', 500), ('c', 300);
        """)
    return path


AOV = """
SELECT SUM(i.price) / NULLIF(COUNT(DISTINCT o.order_id), 0) AS item_sales_aov
FROM ods.order_items i JOIN ods.orders o ON i.order_id = o.order_id
WHERE o.order_status = ? AND o.order_purchase_timestamp >= CAST(? AS TIMESTAMP)
AND o.order_purchase_timestamp < CAST(? AS TIMESTAMP)
"""


def test_reference_executes_and_keeps_null_and_replay_evidence(ods_database):
    sha = fingerprint(ods_database)
    first = ReferenceQuery(
        AOV,
        ("delivered", "2018-07-01", "2018-08-01"),
        ("item_sales_aov",),
        Decimal(".000001"),
    )
    second = ReferenceQuery(
        AOV,
        ("delivered", "2018-09-01", "2018-10-01"),
        ("item_sales_aov",),
        Decimal(".000001"),
    )
    result = execute_reference(
        ods_database, {"first": first, "second": second}, expected_sha256=sha
    )
    assert result["first"] == {
        "sql": AOV,
        "parameters": list(first.parameters),
        "database_sha256": sha,
        "columns": ["item_sales_aov"],
        "numeric_columns": ["item_sales_aov"],
        "rows": [["30.0"]],
        "tolerance": "0.000001",
    }
    assert result["second"]["rows"] == [[None]]
    assert fingerprint(ods_database) == sha


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT order_id FROM dwd.fact_order_items",
        "SELECT * FROM read_csv_auto('anything.csv')",
        "SELECT order_id FROM other.ods.orders",
        "SELECT order_id FROM ods.orders; DELETE FROM ods.orders",
        "SELECT order_id FROM ods.orders WHERE order_id = ?",
    ],
)
def test_reference_rejects_unapproved_sql(ods_database, sql):
    with pytest.raises(ValueError):
        execute_reference(
            ods_database,
            {"invalid": ReferenceQuery(sql, (), (), Decimal(0))},
            expected_sha256=fingerprint(ods_database),
        )


def test_reference_refuses_wrong_snapshot(ods_database):
    with pytest.raises(ValueError, match="fingerprint"):
        execute_reference(ods_database, {}, expected_sha256="wrong")


def test_reference_change_alignment_and_zero_denominators():
    result = reference_change(
        {"rows": [["20.00"]]},
        {"rows": [["22.00"]]},
        by_member=({"rows": [["A", "20"]]}, {"rows": [["B", "22"]]}),
        top_n=1,
    )
    assert result["growth_rate"] == Decimal(".1")
    assert result["aligned_group_count"] == 2
    assert result["groups"][0]["contribution_rate"] == Decimal(11)
    assert result["reconciliation"]["passed"]
    assert reference_change({"rows": [[0]]}, {"rows": [[2]]})["growth_rate"] is None
    assert reference_change({"rows": [[None]]}, {"rows": [[None]]})["delta"] is None
    assert (
        reference_change(
            {"rows": [[0]]},
            {"rows": [[0]]},
            by_member=({"rows": []}, {"rows": []}),
        )["contribution_status"]
        == "near_zero"
    )
