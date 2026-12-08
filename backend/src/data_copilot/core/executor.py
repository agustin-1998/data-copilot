"""Executor: runs approved SQL on the database as the read-only role.

The executor is the last step before the database, so it does not trust its
caller: it validates the SQL again itself, even when the agent already did,
because the MCP server will call it too (ADR 0001). The query then runs as
copilot_reader, whose grants hide personal columns (ADR 0005), inside a
read-only transaction that Postgres cancels after a statement timeout.

estimate_cost asks Postgres for the plan of the same SQL without running it, so
the agent can pause an expensive query for a human first (ADR 0011).

Database errors are not caught here: the caller decides what to tell the user.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg

from data_copilot.config import READER_ROLE, get_settings
from data_copilot.core.semantic import SemanticLayer
from data_copilot.core.sql_validator import validate_sql

STATEMENT_TIMEOUT_MS = 5000
# statement_timeout starts once the query runs; this bounds the wait for the
# connection itself when the database does not answer.
CONNECT_TIMEOUT_S = 5
# Above this EXPLAIN cost a query waits for human approval (ADR 0011). Measured on
# the Olist data: the gold queries cost at most about 30,000, runaway joins 335,000 and up.
EXPENSIVE_QUERY_COST = 100_000


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]


class QueryRejected(Exception):
    """The validator rejected the SQL, so it never reached the database."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def run_query(sql: str, layer: SemanticLayer, *, timeout_ms: int = STATEMENT_TIMEOUT_MS) -> QueryResult:
    """Validate the SQL, run the validator's version and return every row."""
    approved = _approved_sql(sql, layer)
    with _read_only_transaction(timeout_ms) as cursor:
        cursor.execute(approved)
        columns = [column.name for column in cursor.description or []]
        return QueryResult(columns=columns, rows=cursor.fetchall())


def estimate_cost(sql: str, layer: SemanticLayer, *, timeout_ms: int = STATEMENT_TIMEOUT_MS) -> float:
    """Validate the SQL and return Postgres's estimated cost of the validator's version, without running it.

    EXPLAIN only plans the query; EXPLAIN ANALYZE would run it. The cost is the
    planner's estimate of the work, in its own units, not time, and it is as good
    as the table statistics behind it: the statement timeout stays as the net.
    """
    approved = _approved_sql(sql, layer)
    with _read_only_transaction(timeout_ms) as cursor:
        # The same validated SQL that run_query would run, so the plan is the plan of that query.
        cursor.execute("EXPLAIN (FORMAT JSON) " + approved)
        [(plans,)] = cursor.fetchall()
    # One plan per statement; the top node's total cost includes every node below it.
    return float(plans[0]["Plan"]["Total Cost"])


def _approved_sql(sql: str, layer: SemanticLayer) -> str:
    """The validator's version of the SQL: it has the LIMIT and no comments. Only this SQL reaches the database."""
    checked = validate_sql(sql, layer)
    if not checked.approved:
        raise QueryRejected(checked.reason)
    return checked.sql


@contextmanager
def _read_only_transaction(timeout_ms: int = STATEMENT_TIMEOUT_MS) -> Iterator[psycopg.Cursor[Any]]:
    """A cursor as copilot_reader, in a read-only transaction with a statement timeout.

    Postgres itself refuses any write in the transaction, and the transaction is
    rolled back at the end, so nothing it does is kept.

    Private on purpose: the cursor runs any SQL without the validator, so only
    run_query and estimate_cost use it (and the tests that check this layer on its own).
    """
    settings = get_settings()
    with psycopg.connect(**settings.connect_kwargs(READER_ROLE), connect_timeout=CONNECT_TIMEOUT_S) as conn:
        conn.read_only = True  # every transaction on this connection starts as READ ONLY
        with conn.cursor() as cursor:
            # is_local = true: the timeout lasts until the end of this transaction only.
            cursor.execute("SELECT set_config('statement_timeout', %s, true)", (str(timeout_ms),))
            yield cursor
        conn.rollback()
