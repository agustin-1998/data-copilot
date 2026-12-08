"""The executor: runs approved SQL on the database (issue #16).

Written before the executor. The executor is the last step before the database,
so it does not trust its caller: it validates the SQL again itself (ADR 0001),
runs it as copilot_reader in a read-only transaction, and cancels it after a
statement timeout. These tests use the real database.

Issue #24 adds estimate_cost: the EXPLAIN cost of a query, without running it,
so the agent can pause expensive queries for approval (ADR 0011).
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import psycopg
import pytest

from data_copilot.config import READER_ROLE
from data_copilot.core import executor
from data_copilot.core.executor import (
    EXPENSIVE_QUERY_COST,
    STATEMENT_TIMEOUT_MS,
    QueryRejected,
    estimate_cost,
    run_query,
)

# Private: its cursor skips the validator. The two tests below use it to check
# the read-only transaction and the reader role on their own.
from data_copilot.core.executor import _read_only_transaction as read_only_transaction
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer
from data_copilot.core.sql_validator import MAX_ROWS, validate_sql

pytestmark = pytest.mark.usefixtures("olist_data")

LAYER = load_semantic_layer(SEMANTIC_LAYER_PATH)

OCTOBER_2017_REVENUE = """
    SELECT SUM(order_items.price) AS revenue
    FROM orders
    JOIN order_items ON order_items.order_id = orders.order_id
    WHERE orders.order_status = 'delivered'
      AND orders.order_purchase_timestamp >= '2017-10-01'
      AND orders.order_purchase_timestamp < '2017-11-01'
"""

# Every order paired with every item: about 11 billion rows, so it never finishes in time.
SLOW_QUERY = "SELECT COUNT(*) AS pairs FROM orders AS a, order_items AS b"


def test_runs_an_approved_query() -> None:
    result = run_query(OCTOBER_2017_REVENUE, LAYER)
    assert result.columns == ["revenue"]
    assert result.rows == [(Decimal("648247.65"),)]


def test_runs_the_validated_sql_with_its_row_limit() -> None:
    result = run_query("SELECT order_id FROM orders", LAYER)
    assert result.columns == ["order_id"]
    assert len(result.rows) == MAX_ROWS


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "SELECT customer_email FROM customers LIMIT 5",
    ],
)
def test_validates_the_sql_again_before_running_it(sql: str) -> None:
    with pytest.raises(QueryRejected) as rejected:
        run_query(sql, LAYER)
    assert rejected.value.reason


def test_runs_as_the_reader_in_a_read_only_transaction_with_a_5_second_timeout() -> None:
    with read_only_transaction() as cursor:
        cursor.execute(
            "SELECT current_user, current_setting('transaction_read_only'), current_setting('statement_timeout')"
        )
        assert cursor.fetchone() == (READER_ROLE, "on", "5s")


def test_a_write_fails_inside_the_transaction() -> None:
    # The validator stops writes first; this checks the layer behind it.
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction), read_only_transaction() as cursor:
        cursor.execute("CREATE TEMP TABLE scratch (id integer)")


def test_a_slow_query_is_cancelled() -> None:
    start = time.monotonic()
    with pytest.raises(psycopg.errors.QueryCanceled):
        run_query(SLOW_QUERY, LAYER, timeout_ms=200)
    assert time.monotonic() - start < 2


# --- The cost estimate (issue #24, ADR 0011) ------------------------------------


def test_estimate_cost_returns_the_explain_cost_without_running_the_query() -> None:
    cheap = estimate_cost(OCTOBER_2017_REVENUE, LAYER)
    # A 200 ms timeout: if the slow query ran, Postgres would cancel it and this would raise.
    expensive = estimate_cost(SLOW_QUERY, LAYER, timeout_ms=200)

    assert 0 < cheap <= EXPENSIVE_QUERY_COST
    assert expensive > EXPENSIVE_QUERY_COST


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "SELECT customer_email FROM customers LIMIT 5",
    ],
)
def test_estimate_cost_validates_the_sql_first(sql: str) -> None:
    with pytest.raises(QueryRejected) as rejected:
        estimate_cost(sql, LAYER)
    assert rejected.value.reason


class RecordingCursor:
    """Wraps a real cursor and records every statement it executes."""

    def __init__(self, cursor: psycopg.Cursor[Any], statements: list[str]) -> None:
        self.cursor = cursor
        self.statements = statements

    def execute(self, query: Any, params: Any = None) -> Any:
        self.statements.append(str(query))
        return self.cursor.execute(query, params)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.cursor, name)


def test_estimate_cost_runs_explain_without_analyze_in_the_read_only_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The transaction itself is checked above (reader, read-only, timeout); this
    # checks that estimate_cost goes through it and only plans the query.
    statements: list[str] = []

    @contextmanager
    def recording_transaction(timeout_ms: int = STATEMENT_TIMEOUT_MS) -> Iterator[RecordingCursor]:
        with read_only_transaction(timeout_ms) as cursor:
            yield RecordingCursor(cursor, statements)

    monkeypatch.setattr(executor, "_read_only_transaction", recording_transaction)

    estimate_cost(OCTOBER_2017_REVENUE, LAYER)

    [statement] = statements
    assert statement.startswith("EXPLAIN")
    assert "ANALYZE" not in statement.upper()  # ANALYZE would run the query
    # The validator's SQL, the one that would run, with its LIMIT.
    assert statement.endswith(validate_sql(OCTOBER_2017_REVENUE, LAYER).sql)
