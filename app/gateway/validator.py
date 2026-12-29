from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope


class QueryRejected(ValueError):
    """Raised when a SQL draft violates the gateway policy."""


@dataclass(frozen=True)
class ValidatedQuery:
    sql: str


# These are deliberately conservative. Add functions only after reviewing their PostgreSQL
# behavior and adding security coverage for them.
ALLOWED_FUNCTIONS = {
    "sum", "count", "avg", "min", "max", "round", "coalesce", "nullif", "abs",
    "lower", "upper", "substring", "date_trunc", "timestamp_trunc", "extract", "greatest",
    "least", "cast",
}


def validate_select(sql: str, allowed_tables: set[tuple[str, str]]) -> ValidatedQuery:
    if not sql.strip():
        raise QueryRejected("SQL is required")
    if not allowed_tables:
        raise QueryRejected("No source tables have been approved")
    try:
        statements = sqlglot.parse(sql, read="postgres")
    except sqlglot.errors.SqlglotError as exc:
        raise QueryRejected("SQL could not be parsed") from exc
    if len(statements) != 1 or statements[0] is None:
        raise QueryRejected("Exactly one query is allowed")

    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise QueryRejected("Only SELECT queries are allowed")
    if any(isinstance(node, exp.DML) for node in tree.walk()):
        raise QueryRejected("Data-changing statements are not allowed")
    if tree.find(exp.Into) or tree.find(exp.Lock) or tree.find(exp.Command):
        raise QueryRejected("Query contains a forbidden operation")

    for node in tree.walk():
        # SQLGlot models boolean connectors such as AND/OR as Func subclasses too.
        # They are SQL operators, not callable functions, so apply the function allowlist
        # only to actual function expressions.
        if isinstance(node, exp.Func) and not isinstance(node, exp.Connector):
            function_name = node.sql_name().lower()
            if function_name not in ALLOWED_FUNCTIONS:
                raise QueryRejected(f"Function is not approved: {function_name}")
    physical_tables: set[tuple[str, str]] = set()
    for scope in traverse_scope(tree):
        for source in scope.sources.values():
            if isinstance(source, exp.Table):
                schema = (source.db or "public").lower()
                physical_tables.add((schema, source.name.lower()))
    if not physical_tables:
        raise QueryRejected("Query must read an approved table")
    unknown = physical_tables - allowed_tables
    if unknown:
        raise QueryRejected("Query references a table that is not approved")

    return ValidatedQuery(sql=tree.sql(dialect="postgres"))

