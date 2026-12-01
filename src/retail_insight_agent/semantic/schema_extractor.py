from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import duckdb

from ..data.readers import SOURCES

LOGICAL_KEYS = {f"ods.{source.table}": source.key for source in SOURCES}
LOGICAL_KEYS["dwd.fact_order_items"] = ("order_id", "order_item_id")


@dataclass(frozen=True)
class Model:
    kind: str
    columns: dict[str, str]
    primary_key: tuple[str, ...]
    logical_key: tuple[str, ...]
    row_count: int


def open_catalog(database: Path):
    if not database.is_file():
        raise FileNotFoundError(f"DuckDB warehouse missing: {database}")
    return duckdb.connect(
        str(database),
        read_only=True,
        config={"enable_external_access": False, "threads": 2, "memory_limit": "512MB"},
    )


def extract_schema(connection) -> dict[str, Model]:
    columns = defaultdict(dict)
    for schema, table, column, data_type in connection.execute("""
        SELECT table_schema, table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_catalog = current_database()
          AND table_schema IN ('ods', 'dwd', 'dws', 'ads')
        ORDER BY table_schema, table_name, ordinal_position
    """).fetchall():
        columns[f"{schema}.{table}"][column] = data_type

    primary_keys = {
        f"{schema}.{table}": tuple(fields)
        for schema, table, fields in connection.execute("""
            SELECT schema_name, table_name, constraint_column_names
            FROM duckdb_constraints()
            WHERE database_name = current_database() AND constraint_type = 'PRIMARY KEY'
        """).fetchall()
    }

    models = {}
    tables = connection.execute("""
        SELECT table_schema, table_name, table_type
        FROM information_schema.tables
        WHERE table_catalog = current_database()
          AND table_schema IN ('ods', 'dwd', 'dws', 'ads')
        ORDER BY table_schema, table_name
    """).fetchall()
    for schema, table, kind in tables:
        name = f"{schema}.{table}"
        # Identifiers come from the DuckDB catalog and must still be quoted.
        identifier = ".".join(
            '"' + part.replace('"', '""') + '"' for part in (schema, table)
        )
        [(rows,)] = connection.execute(f"SELECT COUNT(*) FROM {identifier}").fetchall()
        logical_key = LOGICAL_KEYS.get(name, ())
        if not set(logical_key) <= columns[name].keys():
            raise ValueError(f"{name}: documented logical key missing from DuckDB")
        models[name] = Model(
            kind, columns[name], primary_keys.get(name, ()), logical_key, rows
        )
    return models
