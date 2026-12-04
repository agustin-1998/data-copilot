"""Executor: runs approved SQL on the database as the read-only role.

The executor is the last step before the database, so it does not trust its
caller: it validates the SQL again itself, even when the agent already did,
because the MCP server will call it too (ADR 0001). The query then runs as
copilot_reader, whose grants hide personal columns (ADR 0005), inside a
read-only transaction that Postgres cancels after a statement timeout.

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
    checked = validate_sql(sql, layer)
    if not checked.approved:
        raise QueryRejected(checked.reason)
    # Only the validator's SQL runs: it has the LIMIT and no comments.
    with _read_only_transaction(timeout_ms) as cursor:
        cursor.execute(checked.sql)
        columns = [column.name for column in cursor.description or []]
        return QueryResult(columns=columns, rows=cursor.fetchall())


@contextmanager
def _read_only_transaction(timeout_ms: int = STATEMENT_TIMEOUT_MS) -> Iterator[psycopg.Cursor[Any]]:
    """A cursor as copilot_reader, in a read-only transaction with a statement timeout.

    Postgres itself refuses any write in the transaction, and the transaction is
    rolled back at the end, so nothing it does is kept.

    Private on purpose: the cursor runs any SQL without the validator, so only
    run_query uses it (and the tests that check this layer on its own).
    """
    settings = get_settings()
    with psycopg.connect(**settings.connect_kwargs(READER_ROLE), connect_timeout=CONNECT_TIMEOUT_S) as conn:
        conn.read_only = True  # every transaction on this connection starts as READ ONLY
        with conn.cursor() as cursor:
            # is_local = true: the timeout lasts until the end of this transaction only.
            cursor.execute("SELECT set_config('statement_timeout', %s, true)", (str(timeout_ms),))
            yield cursor
        conn.rollback()
