"""Run the ODS review pack only. No Agent or Mock is invoked."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp

from retail_insight_agent.evaluation.reference import (
    ReferenceQuery,
    execute_reference,
    reference_change,
)

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "evals/review"


def read_yaml(name):
    return yaml.safe_load((REVIEW / f"{name}.yaml").read_text(encoding="utf-8"))


def relationship_checks():
    keys = {
        "orders": "order_id",
        "order_items": "order_id, order_item_id",
        "customers": "customer_id",
        "products": "product_id",
        "sellers": "seller_id",
        "category_translation": "product_category_name",
    }
    queries = {
        f"duplicates.{table}": f"SELECT {key} FROM ods.{table} GROUP BY {key} HAVING COUNT(*) > 1"
        for table, key in keys.items()
    }
    required = {
        "item_order": ("order_items", "orders", "order_id"),
        "order_buyer": ("orders", "customers", "customer_id"),
        "item_product": ("order_items", "products", "product_id"),
        "item_seller": ("order_items", "sellers", "seller_id"),
    }
    queries.update(
        {
            f"orphans.{name}": f"""
            SELECT COUNT(*) AS count FROM ods.{child} a LEFT JOIN ods.{parent} b
                ON a.{key} = b.{key} WHERE b.{key} IS NULL
        """
            for name, (child, parent, key) in required.items()
        }
    )
    queries["missing_translation_items"] = """
        SELECT COUNT(*) AS count
        FROM ods.order_items i JOIN ods.products p ON i.product_id = p.product_id
        LEFT JOIN ods.category_translation t ON t.product_category_name = p.product_category_name
        WHERE t.product_category_name_english IS NULL
    """
    return {
        key: ReferenceQuery(sql, (), (), Decimal(0)) for key, sql in queries.items()
    }


def audit_metric_sql(tree, metric, filters, key):
    sum_nodes = [(node.this.table, node.this.name) for node in tree.find_all(exp.Sum)]
    assert sum_nodes == (
        [] if metric == "completed_order_count" else [("it", "price")]
    ), key
    counts = list(tree.find_all(exp.Count))
    if metric == "item_sales_amount":
        assert not counts, key
    else:
        assert len(counts) == 1 and isinstance(counts[0].this, exp.Distinct), key
        [column] = counts[0].this.expressions
        assert (column.table, column.name) == ("o", "order_id"), key
    if metric == "item_sales_aov":
        assert (
            len(list(tree.find_all(exp.Div)))
            == len(list(tree.find_all(exp.Nullif)))
            == 1
        ), key

    predicates = (
        tree.args["where"].this.flatten()
        if isinstance(tree.args["where"].this, exp.And)
        else [tree.args["where"].this]
    )
    actual = [(type(node), node.this.table, node.this.name) for node in predicates]
    expected = [
        (exp.EQ, "o", "order_status"),
        (exp.GTE, "o", "order_purchase_timestamp"),
        (exp.LT, "o", "order_purchase_timestamp"),
    ]
    if "customer_state" in filters:
        expected.append(
            (
                exp.In if isinstance(filters["customer_state"], list) else exp.EQ,
                "buyer",
                "customer_state",
            )
        )
    assert actual == expected, key


def audit(database):
    questions = read_yaml("questions")
    expectations = read_yaml("expectations")
    reference = read_yaml("reference_sql")
    assert questions.keys() == expectations["cases"].keys()
    assert Counter(case["split"] for case in questions.values()) == {
        "dev": 20,
        "holdout": 10,
    }
    assert sum(case["smoke"] for case in questions.values()) == 5

    snapshot = reference["database_sha256"]
    queries, reviewed_rows, analysis_cases = {}, {}, {}
    no_sql = 0
    for case_id, turns in expectations["cases"].items():
        assert len(turns) == len(questions[case_id]["turns"])
        for turn_no, turn in enumerate(turns, 1):
            prefix = f"{case_id}/{turn_no}"
            if "analysis" in turn:
                analysis_cases[prefix] = turn["analysis"]
            if not turn.get("queries"):
                assert turn["business_sql_calls"] == 0
                assert turn["status"] in {"error", "needs_clarification"}
                no_sql += 1
            for step, metric, period, dimensions, filters, limit in turn.get(
                "queries", []
            ):
                key = f"{prefix}/{step}"
                template, *params = reference["bindings"][key]
                sql = reference["queries"][template]
                assert params[:3] == ["delivered", *expectations["periods"][period]], (
                    key
                )
                for field, values in filters.items():
                    assert field == "customer_state", key
                    values = values if isinstance(values, list) else [values]
                    assert params[3 : 3 + len(values)] == values, key
                tree = sqlglot.parse_one(sql, read="duckdb")
                audit_metric_sql(tree, metric, filters, key)
                assert bool(tree.args.get("limit")) == (limit is not None), key
                assert len(params) == 3 + sum(
                    len(value) if isinstance(value, list) else 1
                    for value in filters.values()
                ) + int(limit is not None), key
                if limit is not None:
                    assert params[-1] == limit, key
                    ranked = tree.args["order"].expressions
                    assert [
                        (order.this.name, bool(order.args.get("desc")))
                        for order in ranked
                    ] == [
                        (metric, True),
                        *((dimension, False) for dimension in dimensions),
                    ], key
                tolerance = (
                    Decimal("0.000001") if metric == "item_sales_aov" else Decimal(0)
                )
                queries[key] = ReferenceQuery(sql, tuple(params), (metric,), tolerance)
                reviewed_rows[key] = ([*dimensions, metric], limit)

    assert queries.keys() == reference["bindings"].keys()
    relationships = relationship_checks()
    results = execute_reference(
        database, queries | relationships, expected_sha256=snapshot
    )
    for key in relationships:
        if key.startswith("duplicates."):
            assert not results[key]["rows"], key
        elif key.startswith("orphans."):
            assert results[key]["rows"] == [[0]], key
    for key, (columns, limit) in reviewed_rows.items():
        assert results[key]["columns"] == columns, key
        if limit is not None:
            assert len(results[key]["rows"]) == limit, key
        else:
            assert results[key]["rows"], key
    analyses = {}
    for prefix, expected in analysis_cases.items():
        inputs = tuple(
            results[f"{prefix}/{period}_total"] for period in ("baseline", "current")
        )
        groups = (
            tuple(
                results[f"{prefix}/{period}_groups"]
                for period in ("baseline", "current")
            )
            if expected.get("reconcile")
            else None
        )
        analysis = reference_change(
            *inputs,
            by_member=groups,
            unsupported=expected["contribution"] == "unsupported",
            top_n=expected.get("top_n"),
        )
        assert analysis["contribution_status"] == expected["contribution"], prefix
        if groups:
            assert analysis["reconciliation"]["passed"], prefix
        analyses[prefix] = analysis
    return {
        "database_sha256": snapshot,
        "case_counts": dict(Counter(case["split"] for case in questions.values())),
        "turns": sum(len(case["turns"]) for case in questions.values()),
        "zero_sql_turns": no_sql,
        "query_count": len(queries),
        "reference_rows": sum(len(results[key]["rows"]) for key in queries),
        "relationship_checks": {key: results[key] for key in relationships},
        "queries": {key: results[key] for key in queries},
        "analyses": analyses,
    }


def main():
    if not __debug__:
        raise RuntimeError("Reference audit requires enabled assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", type=Path, default=ROOT / "data/warehouse/retailinsight.duckdb"
    )
    args = parser.parse_args()
    print(json.dumps(audit(args.database), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
