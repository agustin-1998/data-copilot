"""The executor: runs approved SQL on the database (issue #16).

Written before the executor. The executor is the last step before the database,
so it does not trust its caller: it validates the SQL again itself (ADR 0001),
runs it as copilot_reader in a read-only transaction, and cancels it after a
statement timeout. These tests use the real database.
"""

import time
from decimal import Decimal

import psycopg
import pytest

from data_copilot.config import READER_ROLE
from data_copilot.core.executor import QueryRejected, run_query

# Private: its cursor skips the validator. The two tests below use it to check
# the read-only transaction and the reader role on their own.
from data_copilot.core.executor import _read_only_transaction as read_only_transaction
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer
from data_copilot.core.sql_validator import MAX_ROWS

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
