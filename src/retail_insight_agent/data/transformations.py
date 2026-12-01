def normalize(connection, source) -> dict[str, int]:
    expressions = []
    for column, kind in source.columns.items():
        expression = column
        if kind == "TIMESTAMP":
            expression = f"try_strptime({column}, '%Y-%m-%d %H:%M:%S')"
        elif kind == "INTEGER":
            expression = f"CASE WHEN regexp_full_match({column}, '[0-9]+') THEN TRY_CAST({column} AS INTEGER) END"
        elif kind.startswith("DECIMAL"):
            expression = (
                f"CASE WHEN regexp_full_match({column}, '[+-]?[0-9]+([.][0-9]{{1,2}})?') "
                f"THEN TRY_CAST({column} AS {kind}) END"
            )
        expressions.append(f"{expression} AS {column}")

    table = source.table
    connection.execute(
        f"CREATE TABLE ods.{table} AS SELECT {', '.join(expressions)} FROM raw_{table}"
    )
    typed_columns = [
        column for column, kind in source.columns.items() if kind != "VARCHAR"
    ]
    if not typed_columns:
        return {}
    # Count conversion failures before dropping the raw staging table.
    counts = []
    for column, expression in zip(source.columns, expressions, strict=True):
        if column in typed_columns:
            value = expression.removesuffix(f" AS {column}")
            counts.append(
                f"COUNT(*) FILTER (WHERE {column} IS NOT NULL AND ({value}) IS NULL)"
            )
    row = connection.execute(f"SELECT {', '.join(counts)} FROM raw_{table}").fetchone()
    return dict(zip(typed_columns, row, strict=True))


def build_models(connection) -> None:
    connection.execute("""
        CREATE SCHEMA dwd;
        CREATE SCHEMA dws;
        CREATE SCHEMA ads;

        CREATE TABLE dwd.fact_order_items AS
        SELECT i.order_id, i.order_item_id, i.product_id, i.seller_id,
               o.customer_id, c.customer_unique_id, o.order_status,
               o.order_purchase_timestamp, o.order_purchase_timestamp::DATE AS order_date,
               COALESCE(c.customer_state, 'UNKNOWN') AS customer_state,
               s.seller_state, p.product_category_name AS source_product_category,
               COALESCE(t.product_category_name_english, 'UNKNOWN') AS product_category,
               i.price, i.freight_value
        FROM ods.order_items i
        JOIN ods.orders o USING (order_id)
        JOIN ods.customers c ON c.customer_id = o.customer_id
        JOIN ods.products p USING (product_id)
        JOIN ods.sellers s USING (seller_id)
        LEFT JOIN ods.category_translation t
            ON t.product_category_name = p.product_category_name;
    """)
    dimensions = {
        "sales_daily": "order_date",
        "sales_by_state": "order_date, customer_state",
        "sales_by_category": "order_date, product_category",
        "sales_by_seller": "order_date, seller_id",
    }
    for name, group in dimensions.items():
        connection.execute(f"""
            CREATE TABLE dws.{name} AS
            SELECT {group}, SUM(price) AS item_sales_amount
            FROM dwd.fact_order_items
            WHERE order_status = 'delivered'
            GROUP BY {group};

            CREATE VIEW ads.ads_{name} AS
            SELECT {group}, item_sales_amount FROM dws.{name};
        """)
