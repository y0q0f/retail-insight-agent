import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from .compiler import CALENDAR_FIELDS
from .models import ErrorCategory, QueryIssue
from .views import VIEW_COLUMNS, VIEW_NAME, VIEW_SCHEMA

# Exact node types intentionally describe the SQL emitted by the Phase 03 compiler.
ALLOWED_NODES = {
    exp.Select,
    exp.From,
    exp.Table,
    exp.Identifier,
    exp.Column,
    exp.Alias,
    exp.Sum,
    exp.Count,
    exp.Distinct,
    exp.Add,
    exp.Div,
    exp.Nullif,
    exp.Literal,
    exp.Where,
    exp.And,
    exp.GTE,
    exp.GT,
    exp.LT,
    exp.EQ,
    exp.NEQ,
    exp.In,
    exp.Placeholder,
    exp.Group,
    exp.Order,
    exp.Ordered,
    exp.Limit,
    exp.Having,
    exp.TimeToStr,
    exp.TimestampTrunc,
    exp.Var,
}
ROOT_ARGS = {"expressions", "from_", "where", "group", "having", "order", "limit"}
CALENDAR_AST = {
    key: sqlglot.parse_one(expression, read="duckdb")
    for key, expression in CALENDAR_FIELDS.items()
}


def _reject(message: str) -> QueryIssue:
    return QueryIssue(ErrorCategory.SQL_VALIDATION_FAILED, message)


def validate_sql(
    sql: str, columns: tuple[str, ...], parameter_count: int, max_limit: int
) -> str:
    """Validate and render a single compiler SELECT. This is not a raw-SQL API."""
    if len(sql) > 16_000:
        raise _reject("SQL exceeds the compiler size bound.")
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except (SqlglotError, RecursionError) as error:
        raise _reject("SQL parser rejected the compiled query.") from error
    if len(statements) != 1 or type(statements[0]) is not exp.Select:
        raise _reject("Expected one SELECT statement.")
    tree = statements[0]
    if any(value for key, value in tree.args.items() if key not in ROOT_ARGS):
        raise _reject("Unexpected SELECT clause.")
    if any(type(node) not in ALLOWED_NODES or node.comments for node in tree.walk()):
        raise _reject("Unsupported SQL expression.")

    tables = list(tree.find_all(exp.Table))
    source = tree.args.get("from_")
    if (
        len(tables) != 1
        or source is None
        or source.this is not tables[0]
        or not isinstance(tables[0].this, exp.Identifier)
        or tables[0].db != VIEW_SCHEMA
        or tables[0].name != VIEW_NAME
        or any(
            value for key, value in tables[0].args.items() if key not in {"this", "db"}
        )
    ):
        raise _reject("The statement must read one approved ADS view.")

    projected = tuple(projection.alias_or_name for projection in tree.expressions)
    if projected != columns:
        raise _reject("Projected columns do not match the plan.")
    for node in tree.find_all(exp.TimeToStr):
        parent = node.parent
        if not any(
            node == expression
            and (
                isinstance(parent, exp.Alias)
                and parent.alias == name
                or isinstance(parent, exp.Group)
                and name in columns
            )
            for name, expression in CALENDAR_AST.items()
        ):
            raise _reject("Unexpected month grouping expression.")
    for node in tree.find_all(exp.Add):
        if node.find_ancestor(exp.Sum) is None:
            raise _reject("Unexpected addition expression.")
    for node in tree.find_all(exp.TimestampTrunc, exp.Var):
        if node.find_ancestor(exp.TimeToStr) is None:
            raise _reject("Unexpected date expression.")
    if (having := tree.args.get("having")) is not None:
        aggregate = tree.expressions[-1]
        condition = having.this
        if not (
            tree.args.get("group")
            and type(condition) is exp.GT
            and isinstance(aggregate, exp.Alias)
            and condition.this == aggregate.this
            and type(condition.expression) is exp.Placeholder
        ):
            raise _reject("Unexpected aggregate threshold.")
    if any(node.parent is not having for node in tree.find_all(exp.GT)):
        raise _reject("Unexpected greater-than comparison.")
    for column in tree.find_all(exp.Column):
        if column.name == "customer_unique_id":
            aggregate = tree.expressions[-1]
            if not (
                aggregate.alias == "completed_customer_count"
                and isinstance(column.parent, exp.Distinct)
                and isinstance(column.parent.parent, exp.Count)
                and aggregate.this is column.parent.parent
                and column.parent.expressions == [column]
            ):
                raise _reject(
                    "Customer identity is only available for the approved count."
                )
        order_reference = (
            isinstance(column.parent, exp.Ordered) and column.name in columns
        )
        if (
            column.table
            or column.db
            or column.catalog
            or not (column.name in VIEW_COLUMNS or order_reference)
        ):
            raise _reject("Unknown or qualified column.")
    limit = tree.args.get("limit")
    bound = limit.expression if isinstance(limit, exp.Limit) else None
    if (
        not isinstance(bound, exp.Literal)
        or not bound.is_int
        or len(bound.this) > len(str(max_limit))
        or not 1 <= int(bound.this) <= max_limit
    ):
        raise _reject("Missing or invalid result limit.")
    for literal in tree.find_all(exp.Literal):
        if literal is not bound and not (
            isinstance(literal.parent, exp.Nullif)
            and literal.is_int
            and literal.this == "0"
            or literal.parent in CALENDAR_AST.values()
        ):
            raise _reject("Values must use positional parameters.")
    placeholders = list(tree.find_all(exp.Placeholder))
    if len(placeholders) != parameter_count or any(
        item.this is not None for item in placeholders
    ):
        raise _reject("Unexpected parameter count or placeholder style.")
    return tree.sql(dialect="duckdb")
