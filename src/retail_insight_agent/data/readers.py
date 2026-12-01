from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Source:
    table: str
    filename: str
    key: tuple[str, ...]
    columns: dict[str, str]


SOURCES = (
    Source(
        "orders",
        "olist_orders_dataset.csv",
        ("order_id",),
        {
            "order_id": "VARCHAR",
            "customer_id": "VARCHAR",
            "order_status": "VARCHAR",
            "order_purchase_timestamp": "TIMESTAMP",
        },
    ),
    Source(
        "order_items",
        "olist_order_items_dataset.csv",
        ("order_id", "order_item_id"),
        {
            "order_id": "VARCHAR",
            "order_item_id": "INTEGER",
            "product_id": "VARCHAR",
            "seller_id": "VARCHAR",
            "price": "DECIMAL(18,2)",
            "freight_value": "DECIMAL(18,2)",
        },
    ),
    Source(
        "customers",
        "olist_customers_dataset.csv",
        ("customer_id",),
        {
            "customer_id": "VARCHAR",
            "customer_unique_id": "VARCHAR",
            "customer_state": "VARCHAR",
        },
    ),
    Source(
        "products",
        "olist_products_dataset.csv",
        ("product_id",),
        {
            "product_id": "VARCHAR",
            "product_category_name": "VARCHAR",
        },
    ),
    Source(
        "sellers",
        "olist_sellers_dataset.csv",
        ("seller_id",),
        {
            "seller_id": "VARCHAR",
            "seller_state": "VARCHAR",
        },
    ),
    Source(
        "category_translation",
        "product_category_name_translation.csv",
        ("product_category_name",),
        {
            "product_category_name": "VARCHAR",
            "product_category_name_english": "VARCHAR",
        },
    ),
)


def source_paths(raw_dir: Path) -> dict[str, Path]:
    paths = {source.table: raw_dir / source.filename for source in SOURCES}
    missing = [path.name for path in paths.values() if not path.is_file()]
    if missing:
        raise FileNotFoundError(
            f"Missing Olist CSV files in {raw_dir}: {', '.join(missing)}"
        )
    return paths


def read_csv(connection, source: Source, path: Path) -> None:
    relation = connection.read_csv(
        str(path),
        header=True,
        all_varchar=True,
        delimiter=",",
        quotechar='"',
        escapechar='"',
    )
    missing = source.columns.keys() - set(relation.columns)
    if missing:
        raise ValueError(f"{path.name}: missing columns: {', '.join(sorted(missing))}")
    columns = ", ".join(
        f"NULLIF(TRIM({column}), '') AS {column}" for column in source.columns
    )
    relation.project(columns).create(f"raw_{source.table}")
