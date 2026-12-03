"""SQL validator: the SQL the model writes is untrusted input (ADR 0007).

sqlglot parses the query into a syntax tree, and every check runs on the tree,
not on the text, so the way the query is written cannot hide what it does. The
checks are allow-lists: one read-only statement, tables from the semantic layer,
allowed functions, no personal columns, and always a LIMIT.

A rejection is a normal outcome (the model writes bad SQL often), so it comes
back as a result with a reason the model can act on, not as an exception. The
read-only role and the column grants stay behind this as the last guarantee
(ADR 0005).
"""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from data_copilot.core.semantic import SemanticLayer

DIALECT = "postgres"
MAX_ROWS = 1000

# Nodes that write, change the schema or the session, or lock rows. The root of
# the tree must be a read; this list catches them anywhere below it, for example
# a DELETE inside a CTE or SELECT ... INTO, which creates a table.
WRITES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Copy,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Grant,
    exp.Set,
    exp.Command,  # anything sqlglot does not understand
    exp.Into,
    exp.Lock,  # FOR UPDATE
)

# The only functions a query may call. Anything else, such as pg_sleep or
# pg_read_file, is rejected. sqlglot gives each known function its own node type.
ALLOWED_FUNCTIONS = {
    # logic: sqlglot stores AND and OR as functions
    exp.And,
    exp.Or,
    # aggregates
    exp.Count,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    # math
    exp.Round,
    exp.Abs,
    exp.Floor,
    exp.Ceil,
    # dates
    exp.Extract,
    exp.TimestampTrunc,
    exp.DateTrunc,
    exp.TimeToStr,  # TO_CHAR
    # text
    exp.Upper,
    exp.Lower,
    exp.Length,
    exp.Concat,
    exp.Substring,
    exp.Trim,
    # conditionals and types
    exp.Case,
    exp.If,  # each WHEN of a CASE
    exp.Coalesce,
    exp.Nullif,
    exp.Greatest,
    exp.Least,
    exp.Cast,  # also DATE '2018-08-31' and price::integer
    # window functions
    exp.RowNumber,
    exp.Rank,
    exp.DenseRank,
    exp.Lag,
    exp.Lead,
}

# The reason goes back to the model, so it never names a personal column (ADR 0005).
PERSONAL_DATA = "The query uses personal data, which is not available."
UNKNOWN_COLUMN = "The query uses a column that is not in its tables. Use only the columns in the semantic layer."


@dataclass(frozen=True)
class ValidationResult:
    approved: bool
    sql: str = ""  # the query to run, with its LIMIT, when approved
    reason: str = ""  # a short reason for the model, when rejected


def validate_sql(sql: str, layer: SemanticLayer) -> ValidationResult:
    """Approve the query and return the SQL to run, or reject it with a reason."""
    try:
        statements = [tree for tree in sqlglot.parse(sql, dialect=DIALECT) if tree is not None]
    except SqlglotError:
        # Fail closed: SQL we cannot read is SQL we cannot check.
        return _reject("The SQL could not be parsed. Write one PostgreSQL SELECT query.")
    if len(statements) != 1:
        return _reject("Only one statement is allowed: write a single SELECT query.")

    # Postgres reads unquoted names in lowercase: CUSTOMERS is customers.
    tree = normalize_identifiers(statements[0], dialect=DIALECT)

    # Each check returns a reason or None; the first reason wins. The order
    # matters: the column check needs tables that exist and no stars.
    reason = (
        _only_reads(tree)
        or _only_known_tables(tree, layer)
        or _no_star(tree)
        or _only_allowed_functions(tree)
        or _limit_is_a_whole_number(tree)
        or _check_columns(tree, layer)
    )
    if reason:
        return _reject(reason)
    # Comments are dropped: the database runs only what was checked.
    return ValidationResult(approved=True, sql=_with_row_limit(tree).sql(dialect=DIALECT, comments=False))


def _reject(reason: str) -> ValidationResult:
    return ValidationResult(approved=False, reason=reason)


def _only_reads(tree: exp.Expression) -> str | None:
    is_read = isinstance(tree, (exp.Select, exp.SetOperation))  # SetOperation: UNION, INTERSECT, EXCEPT
    if not is_read or tree.find(*WRITES):
        return "Only reads are allowed: write a single SELECT query."
    return None


def _only_known_tables(tree: exp.Expression, layer: SemanticLayer) -> str | None:
    allowed = {table.name for table in layer.tables}
    # A CTE name is used like a table, but it is part of the query itself.
    cte_names = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not table.db and table.name in cte_names:
            continue
        in_public_schema = table.db in ("", "public") and not table.catalog
        if not (in_public_schema and table.name in allowed):
            name = ".".join(part for part in (table.catalog, table.db, table.name) if part)
            return f"The table {name} is not available. Use only the tables in the semantic layer."
    return None


def _no_star(tree: exp.Expression) -> str | None:
    # A star can bring personal columns without naming them. COUNT(*) only counts rows.
    for star in tree.find_all(exp.Star):
        if not isinstance(star.parent, exp.Count):
            return "SELECT * is not allowed: name the columns you need."
    return None


def _only_allowed_functions(tree: exp.Expression) -> str | None:
    for function in tree.find_all(exp.Func):
        # Exact type, not isinstance: a subclass is a different function.
        if type(function) not in ALLOWED_FUNCTIONS:
            name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
            return f"The function {name.lower()} is not allowed."
    return None


def _limit_is_a_whole_number(tree: exp.Expression) -> str | None:
    # One way to limit rows, so the cap below always knows the number.
    # LIMIT ALL, LIMIT (SELECT ...) and FETCH FIRST are rejected.
    limit = tree.args.get("limit")
    if limit is None:
        return None
    is_whole_number = (
        isinstance(limit, exp.Limit) and isinstance(limit.expression, exp.Literal) and limit.expression.is_int
    )
    if not is_whole_number:
        return "Limit rows with LIMIT and a whole number, for example LIMIT 100."
    return None


def _check_columns(tree: exp.Expression, layer: SemanticLayer) -> str | None:
    """Every column must exist, be named one by one, and not be personal."""
    # qualify resolves every column to its table, through aliases, subqueries and
    # CTEs, and fails on columns it cannot find. It rewrites the tree, so it works
    # on a copy: the query we return stays as the model wrote it.
    schema = {table.name: {column.name: "text" for column in table.columns} for table in layer.tables}
    personal = {(table.name, column.name) for table in layer.tables for column in table.columns if column.personal}
    try:
        qualified = qualify(
            tree.copy(),
            schema=schema,
            dialect=DIALECT,
            validate_qualify_columns=True,
            expand_stars=False,
            quote_identifiers=False,
        )
    except SqlglotError:
        return UNKNOWN_COLUMN

    # In Postgres, a table name used as a column (SELECT c FROM customers AS c)
    # is the whole row, personal columns included: a star without the star.
    if qualified.find(exp.TableColumn):
        return "Whole-row references are not allowed: name the columns you need."

    # A scope is one SELECT: the main query, each subquery and each CTE.
    for scope in traverse_scope(qualified):
        for column in scope.columns:
            source = _source_of(column, scope)
            if source is None:
                return UNKNOWN_COLUMN  # fail closed: a column we cannot place
            # A column from a subquery or CTE was already checked inside it.
            if isinstance(source, exp.Table) and (source.name, column.name) in personal:
                return PERSONAL_DATA
    return None


def _source_of(column: exp.Column, scope: Scope) -> exp.Expression | Scope | None:
    """The table, subquery or CTE a column comes from.

    A correlated subquery can use a table from the query around it, so the
    search goes up through the outer scopes.
    """
    while scope is not None:
        if column.table in scope.sources:
            return scope.sources[column.table]
        scope = scope.parent
    return None


def _with_row_limit(tree: exp.Expression) -> exp.Expression:
    """Add LIMIT MAX_ROWS when there is none, or lower a higher one, on the tree."""
    limit = tree.args.get("limit")
    if limit is None or int(limit.expression.this) > MAX_ROWS:
        return tree.limit(MAX_ROWS)
    return tree
