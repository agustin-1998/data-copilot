"""The reader reads every table, but never the personal columns of customers (ADR 0005)."""

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege

ALLOWED_TABLES = [
    "regions",
    "sellers",
    "products",
    "orders",
    "order_items",
    "order_payments",
    "order_reviews",
]
PERSONAL_COLUMNS = ["customer_name", "customer_email", "customer_phone"]


@pytest.mark.parametrize("table", ALLOWED_TABLES)
def test_reader_can_read_allowed_tables(reader: psycopg.Connection, table: str) -> None:
    reader.execute(f"SELECT * FROM {table} LIMIT 1")


def test_reader_can_read_the_non_personal_customer_columns(reader: psycopg.Connection) -> None:
    reader.execute(
        "SELECT customer_id, customer_unique_id, customer_zip_code_prefix, customer_city, customer_state "
        "FROM customers LIMIT 1"
    )


@pytest.mark.parametrize("column", PERSONAL_COLUMNS)
def test_reader_cannot_read_personal_columns(reader: psycopg.Connection, column: str) -> None:
    with pytest.raises(InsufficientPrivilege):
        reader.execute(f"SELECT {column} FROM customers LIMIT 1")


def test_select_star_on_customers_is_rejected(reader: psycopg.Connection) -> None:
    # * includes the personal columns, so the whole query is refused.
    with pytest.raises(InsufficientPrivilege):
        reader.execute("SELECT * FROM customers LIMIT 1")


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO regions VALUES ('XX', 'Nowhere', 'None')",
        "UPDATE orders SET order_status = 'canceled'",
        "DELETE FROM order_items",
        "TRUNCATE customers",
    ],
)
def test_reader_still_cannot_write(reader: psycopg.Connection, statement: str) -> None:
    with pytest.raises(InsufficientPrivilege):
        reader.execute(statement)
