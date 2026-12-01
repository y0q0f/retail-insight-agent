import hashlib
import json
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import Timer
from time import perf_counter

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from .compiler import CompiledQuery
from .models import ErrorCategory, QueryIssue, QueryLimits
from .sql_validator import validate_sql
from .views import VIEW_NAME, VIEW_SCHEMA, VIEW_SELECT

DUCKDB_SETTINGS = {
    "enable_external_access": False,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "lock_configuration": True,
    "threads": 2,
    "memory_limit": "128MB",
    "max_temp_directory_size": "0B",
}


@dataclass(frozen=True)
class Execution:
    columns: list[str]
    rows: list[list]
    sql: str
    elapsed_ms: float


def snapshot_id(database: Path) -> str:
    stat = database.stat()
    identity = (
        stat.st_dev,
        stat.st_ino,
        stat.st_size,
        stat.st_mtime_ns,
        stat.st_ctime_ns,
    )
    return hashlib.sha256(repr(identity).encode()).hexdigest()[:24]


def _check_view(connection) -> None:
    views = connection.execute(
        """
        SELECT sql FROM duckdb_views()
        WHERE database_name = current_database() AND schema_name = ?
          AND view_name = ? AND NOT temporary AND NOT internal
        """,
        [VIEW_SCHEMA, VIEW_NAME],
    ).fetchall()
    if len(views) == 1 and views[0][0]:
        try:
            definition = sqlglot.parse_one(views[0][0], read="duckdb")
            expected = sqlglot.parse_one(VIEW_SELECT, read="duckdb")
            if isinstance(definition, exp.Create) and definition.expression == expected:
                return
        except SqlglotError:
            pass
    raise QueryIssue(
        ErrorCategory.CONFIGURATION_ERROR,
        "Install the approved query ADS view before querying.",
    )


def check_query_view(database: Path) -> None:
    with closing(
        duckdb.connect(str(database), read_only=True, config=DUCKDB_SETTINGS)
    ) as connection:
        _check_view(connection)


def _collect_rows(connection, limits: QueryLimits) -> list[list]:
    rows = []
    bytes_used = 2
    while (row := connection.fetchone()) is not None:
        bytes_used += len(
            json.dumps(
                row, default=str, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        )
        bytes_used += bool(rows)
        if len(rows) >= limits.max_rows or bytes_used > limits.max_result_bytes:
            raise QueryIssue(
                ErrorCategory.RESOURCE_LIMIT,
                "Result exceeds the configured row or data-size limit.",
            )
        rows.append(list(row))
    return rows


def execute_query(
    database: Path, query: CompiledQuery, limits: QueryLimits, expected_snapshot: str
) -> Execution:
    sql = validate_sql(query.sql, query.columns, len(query.values), limits.max_rows + 1)
    started = perf_counter()
    try:
        if snapshot_id(database) != expected_snapshot:
            raise QueryIssue(
                ErrorCategory.CONFIGURATION_ERROR,
                "Warehouse changed; reopen the query tools.",
            )
        with closing(
            duckdb.connect(str(database), read_only=True, config=DUCKDB_SETTINGS)
        ) as connection:
            remaining = limits.timeout_seconds - (perf_counter() - started)
            if remaining <= 0:
                raise QueryIssue(ErrorCategory.TIMEOUT, "Query exceeded its deadline.")
            timer = Timer(remaining, connection.interrupt)
            timer.start()
            try:
                _check_view(connection)
                connection.execute(sql, query.values)
                columns = [column[0] for column in connection.description]
                if tuple(columns) != query.columns:
                    raise QueryIssue(
                        ErrorCategory.EXECUTION_FAILED, "Unexpected result schema."
                    )
                rows = _collect_rows(connection, limits)
            finally:
                timer.cancel()
                timer.join()
        if perf_counter() - started >= limits.timeout_seconds:
            raise QueryIssue(ErrorCategory.TIMEOUT, "Query exceeded its deadline.")
        if snapshot_id(database) != expected_snapshot:
            raise QueryIssue(
                ErrorCategory.CONFIGURATION_ERROR,
                "Warehouse changed; reopen the query tools.",
            )
    except duckdb.InterruptException as error:
        raise QueryIssue(
            ErrorCategory.TIMEOUT, "Query exceeded its deadline."
        ) from error
    except duckdb.OutOfMemoryException as error:
        raise QueryIssue(
            ErrorCategory.RESOURCE_LIMIT, "DuckDB exceeded its memory or spill limit."
        ) from error
    except (duckdb.BinderException, duckdb.ParserException) as error:
        raise QueryIssue(
            ErrorCategory.EXECUTION_FAILED,
            "DuckDB could not bind the compiled query.",
            repairable=True,
        ) from error
    except OSError as error:
        raise QueryIssue(
            ErrorCategory.CONFIGURATION_ERROR, "Warehouse is unavailable."
        ) from error
    except duckdb.Error as error:
        raise QueryIssue(
            ErrorCategory.EXECUTION_FAILED, "DuckDB query execution failed."
        ) from error
    return Execution(columns, rows, sql, round((perf_counter() - started) * 1000, 3))
