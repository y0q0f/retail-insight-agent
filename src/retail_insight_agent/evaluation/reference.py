"""Reference-side execution. This module has no application or planner imports."""

from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import file_digest
from pathlib import Path
from threading import Timer

import duckdb
import sqlglot
from sqlglot import exp

ODS = {
    "order_items",
    "orders",
    "customers",
    "products",
    "sellers",
    "category_translation",
}
SQL_NODES = {
    exp.Select,
    exp.From,
    exp.Table,
    exp.Identifier,
    exp.TableAlias,
    exp.Column,
    exp.Alias,
    exp.Join,
    exp.Where,
    exp.And,
    exp.EQ,
    exp.NEQ,
    exp.GTE,
    exp.GT,
    exp.Is,
    exp.Null,
    exp.Star,
    exp.Having,
    exp.LT,
    exp.In,
    exp.Placeholder,
    exp.Group,
    exp.Order,
    exp.Ordered,
    exp.Limit,
    exp.Sum,
    exp.Count,
    exp.Distinct,
    exp.Div,
    exp.Nullif,
    exp.Coalesce,
    exp.Literal,
    exp.Cast,
    exp.DataType,
    exp.DataTypeParam,
}
MAX_ROWS = 1000


@dataclass(frozen=True)
class ReferenceQuery:
    sql: str
    parameters: tuple[str | int, ...]
    numeric_columns: tuple[str, ...]
    tolerance: Decimal


def fingerprint(database: Path) -> str:
    with database.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _validate(query: ReferenceQuery) -> None:
    if (
        len(query.sql) > 16_000
        or not query.tolerance.is_finite()
        or query.tolerance < 0
    ):
        raise ValueError("Invalid reference query bounds")
    statements = sqlglot.parse(query.sql, read="duckdb")
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        raise ValueError("Reference SQL must be one SELECT")
    tree = statements[0]
    if any(type(node) not in SQL_NODES for node in tree.walk()):
        raise ValueError("Reference SQL contains an unsupported expression")
    tables = list(tree.find_all(exp.Table))
    if not tables or any(
        table.db != "ods"
        or table.catalog
        or table.name not in ODS
        or not isinstance(table.this, exp.Identifier)
        for table in tables
    ):
        raise ValueError("Reference SQL must read approved local ODS tables")
    placeholders = list(tree.find_all(exp.Placeholder))
    if len(placeholders) != len(query.parameters) or any(p.this for p in placeholders):
        raise ValueError("Reference SQL requires matching positional bindings")


def _json_cell(value):
    if isinstance(value, (Decimal, float)):
        return str(value)
    if value is None or type(value) in {int, str}:
        return value
    raise ValueError("Unsupported reference result type")


def execute_reference(
    database: Path, queries: dict[str, ReferenceQuery], *, expected_sha256: str
) -> dict[str, dict]:
    """Execute reviewed SQL on the original warehouse and retain replay evidence."""
    if fingerprint(database) != expected_sha256:
        raise ValueError("Reference warehouse fingerprint differs")
    for query in queries.values():
        _validate(query)

    results = {}
    settings = {"enable_external_access": False, "threads": 1, "memory_limit": "256MB"}
    with closing(
        duckdb.connect(str(database), read_only=True, config=settings)
    ) as conn:
        for key, query in queries.items():
            timer = Timer(5, conn.interrupt)
            timer.start()
            try:
                conn.execute(query.sql, query.parameters)
                columns = [column[0] for column in conn.description]
                rows = conn.fetchmany(MAX_ROWS + 1)
            finally:
                timer.cancel()
                timer.join()
            if len(rows) > MAX_ROWS:
                raise ValueError(f"{key}: reference result exceeds the row bound")
            if len(set(columns)) != len(columns) or not set(
                query.numeric_columns
            ) <= set(columns):
                raise ValueError(f"{key}: unexpected reference result columns")
            results[key] = {
                "sql": query.sql,
                "parameters": list(query.parameters),
                "database_sha256": expected_sha256,
                "columns": columns,
                "numeric_columns": list(query.numeric_columns),
                "tolerance": str(query.tolerance),
                "rows": [[_json_cell(value) for value in row] for row in rows],
            }
    if fingerprint(database) != expected_sha256:
        raise ValueError("Reference warehouse changed during execution")
    return results


def _scalar(result: dict) -> Decimal | None:
    [(value,)] = result["rows"]
    return Decimal(str(value)) if value is not None else None


def _groups(result: dict) -> dict[str, Decimal]:
    groups = {member: Decimal(str(value)) for member, value in result["rows"]}
    if len(groups) != len(result["rows"]):
        raise ValueError("Duplicate reference group")
    return groups


def reference_change(
    baseline: dict,
    current: dict,
    *,
    by_member: tuple[dict, dict] | None = None,
    unsupported: bool = False,
    top_n: int | None = None,
) -> dict:
    """Read independent aggregates and derive reviewed Phase 05 output values."""
    if unsupported and by_member is not None:
        raise ValueError("Unsupported breakdown cannot have group results")
    before, after = _scalar(baseline), _scalar(current)
    with localcontext(prec=48):
        delta = after - before if None not in (before, after) else None
        result = {
            "baseline": before,
            "current": after,
            "delta": delta,
            "growth_rate": delta / before if delta is not None and before else None,
            "contribution_status": "unsupported" if unsupported else "not_requested",
            "aligned_group_count": 0,
            "groups": [],
            "reconciliation": None,
        }
        if by_member is None:
            return result

        prior, latest = map(_groups, by_member)
        prior_sum, latest_sum = (
            sum(prior.values(), Decimal(0)),
            sum(latest.values(), Decimal(0)),
        )
        net_sum = latest_sum - prior_sum
        comparisons = zip(
            ("baseline", "current", "delta"),
            (before, after, delta),
            (prior_sum, latest_sum, net_sum),
            strict=True,
        )
        errors = {
            name: abs(expected - grouped) if expected is not None else None
            for name, expected, grouped in comparisons
        }
        # Supported contribution measures use exact cents or integer order counts.
        passed = all(error == 0 for error in errors.values())
        if delta is None:
            status = "missing_total"
        elif not passed:
            status = "reconciliation_failed"
        elif delta == 0:
            status = "near_zero"
        else:
            status = "available"

        groups = []
        for member in prior.keys() | latest.keys():
            old = prior.get(member, Decimal(0))
            new = latest.get(member, Decimal(0))
            change = new - old
            groups.append(
                {
                    "member": member,
                    "baseline": old,
                    "current": new,
                    "delta": change,
                    "contribution_rate": change / delta
                    if status == "available"
                    else None,
                }
            )
        groups.sort(key=lambda group: (-abs(group["delta"]), group["member"]))
        result.update(
            contribution_status=status,
            aligned_group_count=len(groups),
            groups=groups[:top_n],
            reconciliation={
                "passed": passed,
                "baseline_group_sum": prior_sum,
                "current_group_sum": latest_sum,
                "group_delta_sum": net_sum,
                **{f"{key}_error": value for key, value in errors.items()},
            },
        )
        return result
