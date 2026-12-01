from contextlib import closing
from pathlib import Path

import duckdb

VIEW_SCHEMA = "ads"
VIEW_NAME = "ads_query_order_items"
VIEW = f"{VIEW_SCHEMA}.{VIEW_NAME}"
SOURCE = "dwd.fact_order_items"
VIEW_COLUMNS = {
    "order_id": "VARCHAR",
    "customer_unique_id": "VARCHAR",
    "order_status": "VARCHAR",
    "order_purchase_timestamp": "TIMESTAMP",
    "customer_state": "VARCHAR",
    "seller_state": "VARCHAR",
    "product_category": "VARCHAR",
    "seller_id": "VARCHAR",
    "price": "DECIMAL(18,2)",
    "freight_value": "DECIMAL(18,2)",
}
VIEW_SELECT = f"SELECT {', '.join(VIEW_COLUMNS)} FROM {SOURCE}"


def install_query_view(database: Path) -> None:
    """Administrative setup for a trusted, locally built Phase 01 warehouse."""
    if not database.is_file():
        raise FileNotFoundError(f"Warehouse does not exist: {database}")
    with closing(
        duckdb.connect(str(database), config={"enable_external_access": False})
    ) as connection:
        connection.execute(f"CREATE OR REPLACE VIEW {VIEW} AS {VIEW_SELECT}")
