import json


class DataQualityError(ValueError):
    """The input cannot produce a reconciled warehouse."""

    def __init__(self, issues: dict, profile: dict):
        self.issues = issues
        self.profile = profile
        super().__init__(
            f"Olist quality checks failed: {json.dumps(issues, sort_keys=True)}"
        )


REQUIRED_VALUES = {
    "orders": ("customer_id", "order_status", "order_purchase_timestamp"),
    "order_items": ("product_id", "seller_id", "price", "freight_value"),
    "customers": ("customer_unique_id",),
}

CORE_RELATIONSHIPS = (
    ("order_items", "order_id", "orders"),
    ("orders", "customer_id", "customers"),
    ("order_items", "product_id", "products"),
    ("order_items", "seller_id", "sellers"),
)


def table_quality(connection, source, invalid_values: dict[str, int]) -> dict:
    table = f"ods.{source.table}"
    key = ", ".join(source.key)
    duplicate_rows = connection.execute(f"""
        SELECT COALESCE(SUM(n - 1), 0)
        FROM (SELECT COUNT(*) AS n FROM {table} GROUP BY {key}) AS counts
    """).fetchone()[0]
    null_counts = ", ".join(
        f"COUNT(*) FILTER (WHERE {column} IS NULL)" for column in source.columns
    )
    rows, *nulls = connection.execute(
        f"SELECT COUNT(*), {null_counts} FROM {table}"
    ).fetchone()
    return {
        "rows": rows,
        "duplicate_key_rows": duplicate_rows,
        "null_counts": dict(zip(source.columns, nulls, strict=True)),
        "invalid_values": invalid_values,
    }


def validate_sources(connection, profile: dict, sources) -> None:
    issues = {}
    for source in sources:
        stats = profile["sources"][source.table]
        required = (*source.key, *REQUIRED_VALUES.get(source.table, ()))
        problems = {
            "duplicate_key_rows": stats["duplicate_key_rows"],
            "required_nulls": {
                name: stats["null_counts"][name]
                for name in required
                if stats["null_counts"][name]
            },
            "invalid_values": {
                name: count for name, count in stats["invalid_values"].items() if count
            },
        }
        if any(problems.values()):
            issues[source.filename] = {
                key: value for key, value in problems.items() if value
            }

    orphan_counts = {}
    for child, field, parent in CORE_RELATIONSHIPS:
        orphan_counts[f"{child}.{field}->{parent}"] = connection.execute(f"""
            SELECT COUNT(*) FROM ods.{child} c
            ANTI JOIN ods.{parent} p ON c.{field} = p.{field}
            WHERE c.{field} IS NOT NULL
        """).fetchone()[0]
    profile["orphan_foreign_keys"] = orphan_counts
    orphans = {name: count for name, count in orphan_counts.items() if count}
    if orphans:
        issues["orphan_foreign_keys"] = orphans
    if issues:
        raise DataQualityError(issues, profile)


def reconcile(connection, profile: dict) -> None:
    source_rows, source_sales = connection.execute("""
        SELECT COUNT(*), COALESCE(SUM(i.price) FILTER (WHERE o.order_status = 'delivered'), 0)
        FROM ods.order_items i JOIN ods.orders o USING (order_id)
    """).fetchone()
    fact_rows, fact_sales, unknown_categories = connection.execute("""
        SELECT COUNT(*), COALESCE(SUM(price) FILTER (WHERE order_status = 'delivered'), 0),
               COUNT(*) FILTER (WHERE product_category = 'UNKNOWN')
        FROM dwd.fact_order_items
    """).fetchone()
    if (
        source_rows != profile["sources"]["order_items"]["rows"]
        or fact_rows != source_rows
    ):
        raise DataQualityError(
            {"item_row_count_mismatch": [source_rows, fact_rows]}, profile
        )
    if fact_sales != source_sales:
        raise DataQualityError(
            {"item_sales_mismatch": [str(source_sales), str(fact_sales)]}, profile
        )

    profile["unknown_category_item_rows"] = unknown_categories
    profile["unmapped_product_category_rows"] = connection.execute("""
        SELECT COUNT(*) FROM ods.products p
        ANTI JOIN ods.category_translation t USING (product_category_name)
        WHERE p.product_category_name IS NOT NULL
    """).fetchone()[0]
    profile["item_sales_amount_brl"] = str(fact_sales)
    profile["layers"] = {
        "ods": {name: stats["rows"] for name, stats in profile["sources"].items()},
        "dwd": {"fact_order_items": fact_rows},
        "dws": {},
        "ads": {},
    }
    # Schema and names are supplied by the static transformations, never by callers.
    tables = connection.execute("""
        SELECT table_schema, table_name FROM information_schema.tables
        WHERE table_schema IN ('dws', 'ads') ORDER BY table_schema, table_name
    """).fetchall()
    for schema, name in tables:
        [(rows, sales)] = connection.execute(
            f"SELECT COUNT(*), COALESCE(SUM(item_sales_amount), 0) FROM {schema}.{name}"
        ).fetchall()
        if sales != source_sales:
            raise DataQualityError(
                {"aggregate_sales_mismatch": f"{schema}.{name}"}, profile
            )
        profile["layers"][schema][name] = rows
