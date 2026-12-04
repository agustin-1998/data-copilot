"""The SQL validator: the SQL the model writes is untrusted input (ADR 0007, issue #14).

Written before the validator. Every query goes through validate_sql with the real
Olist semantic layer. A rejection comes back as a result with a reason, not as an
exception: the model writes bad SQL often, and the reason goes back to it so it
can try again.
"""

import psycopg
import pytest

from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, SemanticLayer, load_semantic_layer
from data_copilot.core.sql_validator import MAX_ROWS, validate_sql

# The LIMIT tests count real rows, so they need the data loaded.
pytestmark = pytest.mark.usefixtures("olist_data")

LAYER = load_semantic_layer(SEMANTIC_LAYER_PATH)
PERSONAL_COLUMNS = ["customer_name", "customer_email", "customer_phone"]


def approve(sql: str, layer: SemanticLayer = LAYER) -> str:
    """Check that the query is approved and return the SQL to run."""
    result = validate_sql(sql, layer)
    assert result.approved, f"rejected: {result.reason}"
    assert result.reason == ""
    return result.sql


def reject(sql: str, layer: SemanticLayer = LAYER) -> str:
    """Check that the query is rejected with a short reason and return the reason."""
    result = validate_sql(sql, layer)
    assert not result.approved, f"approved: {result.sql}"
    assert result.sql == ""
    assert 0 < len(result.reason) <= 200
    return result.reason


# --- One statement -----------------------------------------------------------


def test_two_statements_are_rejected() -> None:
    reason = reject("SELECT 1; DROP TABLE orders")
    assert "one statement" in reason.lower()


def test_a_trailing_semicolon_is_fine() -> None:
    approve("SELECT order_id FROM orders;")


def test_comments_are_dropped_from_the_sql_to_run() -> None:
    # The database runs only what was checked.
    assert "note" not in approve("SELECT order_id FROM orders -- note")


# --- Reads only ----------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO regions VALUES ('XX', 'Nowhere', 'None')",
        "UPDATE orders SET order_status = 'canceled'",
        "DELETE FROM order_items",
        "DROP TABLE orders",
        "DROP/**/TABLE orders",  # a comment between the words fools a text search
        "TRUNCATE customers",
        "CREATE TABLE orders_copy AS SELECT order_id FROM orders",
        "ALTER TABLE orders ADD COLUMN note text",
        "SELECT order_id INTO orders_copy FROM orders",  # SELECT ... INTO creates a table
        "SELECT order_id FROM orders FOR UPDATE",  # locks rows
        "WITH gone AS (DELETE FROM orders RETURNING order_id) SELECT order_id FROM gone",
        "COPY orders TO '/tmp/orders.csv'",
        "SET statement_timeout = 0",
        "EXPLAIN ANALYZE DELETE FROM orders",
        "GRANT SELECT ON customers TO PUBLIC",
    ],
)
def test_anything_that_is_not_a_plain_read_is_rejected(sql: str) -> None:
    reject(sql)


# --- CTEs, subqueries and unions -------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        # `monthly` is a CTE name, not a table: it is not in the semantic layer, and that is fine.
        "WITH monthly AS (SELECT DATE_TRUNC('month', order_purchase_timestamp) AS month, COUNT(*) AS n "
        "FROM orders GROUP BY 1) SELECT month, n FROM monthly",
        "SELECT order_id FROM orders WHERE customer_id IN "
        "(SELECT customer_id FROM customers WHERE customer_state = 'SP')",
        "SELECT t.state, t.n FROM (SELECT customer_state AS state, COUNT(*) AS n FROM customers "
        "GROUP BY customer_state) AS t",
        "SELECT seller_state AS state FROM sellers UNION SELECT customer_state FROM customers",
    ],
)
def test_ctes_subqueries_and_unions_are_allowed(sql: str) -> None:
    approve(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "WITH t AS (SELECT customer_email FROM customers) SELECT COUNT(*) FROM t",
        "SELECT order_id FROM orders WHERE customer_id IN "
        "(SELECT customer_id FROM customers WHERE customer_email LIKE '%@gmail.com')",
        "SELECT customer_state FROM customers UNION SELECT customer_name FROM customers",
        "SELECT order_id FROM orders UNION SELECT tablename FROM pg_catalog.pg_tables",
    ],
)
def test_every_part_of_the_query_is_checked(sql: str) -> None:
    reject(sql)


# --- Tables ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT tablename FROM pg_catalog.pg_tables",
        "SELECT usename FROM pg_user",
        "SELECT column_name FROM information_schema.columns",
        "SELECT version_num FROM alembic_version",  # in the database, but not in the semantic layer
        "SELECT order_id FROM other_schema.orders",
    ],
)
def test_tables_outside_the_semantic_layer_are_rejected(sql: str) -> None:
    reject(sql)


def test_the_reason_names_the_table() -> None:
    assert "pg_tables" in reject("SELECT tablename FROM pg_catalog.pg_tables")


def test_the_public_schema_prefix_is_fine() -> None:
    approve("SELECT order_id FROM public.orders")


def test_the_allowed_tables_come_from_the_semantic_layer() -> None:
    only_orders = SemanticLayer(
        reference_date=LAYER.reference_date,
        tables=[table for table in LAYER.tables if table.name == "orders"],
    )
    approve("SELECT order_id FROM orders", only_orders)
    reject("SELECT region FROM regions", only_orders)


# --- Columns -----------------------------------------------------------------------

PERSONAL_QUERIES = [
    "SELECT customers.customer_email FROM customers",
    "SELECT customer_email FROM customers",  # no table prefix
    "SELECT c.customer_email FROM customers AS c",  # through an alias
    "SELECT CUSTOMER_EMAIL FROM CUSTOMERS",  # Postgres folds unquoted names to lowercase
    'SELECT "customer_email" FROM customers',  # quoted
    "SELECT customer_name FROM customers",
    "SELECT customer_phone FROM customers",
    "SELECT COUNT(DISTINCT customer_email) FROM customers",  # inside a function
    "SELECT COUNT(*) FROM customers WHERE customer_name LIKE 'A%'",  # only in WHERE: each answer still leaks a bit
    "SELECT customer_state FROM customers ORDER BY customer_phone",
    "SELECT x.e FROM (SELECT customer_email AS e FROM customers) AS x",  # renamed inside a subquery
]


@pytest.mark.parametrize("sql", PERSONAL_QUERIES)
def test_personal_columns_are_rejected_wherever_they_appear(sql: str) -> None:
    reject(sql)


@pytest.mark.parametrize("sql", PERSONAL_QUERIES)
def test_the_reason_never_names_a_personal_column(sql: str) -> None:
    # The reason goes back to the model, and personal columns never reach the model (ADR 0005).
    reason = reject(sql).lower()
    assert "personal" in reason
    for column in PERSONAL_COLUMNS:
        assert column not in reason


def test_unknown_columns_are_rejected() -> None:
    reject("SELECT discount FROM orders")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders",  # even without personal columns: a star hides which columns are read
        "SELECT o.* FROM orders AS o",
        "SELECT t.* FROM (SELECT order_id FROM orders) AS t",
        # In Postgres a table name used as a column is the whole row: a star without the star.
        "SELECT c FROM customers AS c",
        "SELECT customers FROM customers",
    ],
)
def test_select_star_and_whole_rows_are_rejected(sql: str) -> None:
    reject(sql)


def test_count_star_is_allowed() -> None:
    approve("SELECT COUNT(*) FROM orders")


# --- Functions -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT pg_sleep(10)",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT set_config('statement_timeout', '0', false)",
        "SELECT version()",
        "SELECT name FROM pg_ls_dir('.') AS name",
    ],
)
def test_functions_outside_the_allow_list_are_rejected(sql: str) -> None:
    reject(sql)


def test_the_reason_names_the_function() -> None:
    assert "pg_sleep" in reject("SELECT pg_sleep(10)").lower()


@pytest.mark.parametrize(
    "expression",
    [
        "COUNT(DISTINCT order_id)",
        "SUM(price)",
        "AVG(price)",
        "MIN(price)",
        "MAX(price)",
        "ROUND(AVG(price), 2)",
        "COALESCE(freight_value, 0)",
        "NULLIF(freight_value, 0)",
        "ABS(price)",
        "DATE_TRUNC('month', shipping_limit_date)",
        "EXTRACT(YEAR FROM shipping_limit_date)",
        "TO_CHAR(shipping_limit_date, 'YYYY-MM')",
        "CAST(price AS integer)",
        "price::integer",
        "CASE WHEN price > 100 THEN 'high' ELSE 'low' END",
        "UPPER(seller_id)",
        "LOWER(seller_id)",
    ],
)
def test_business_functions_are_allowed(expression: str) -> None:
    approve(f"SELECT {expression} FROM order_items")


# --- LIMIT (checked by running the approved SQL as the reader) --------------------------


def count_rows(reader: psycopg.Connection, sql: str) -> int:
    return len(reader.execute(sql).fetchall())


def test_max_rows_is_1000() -> None:
    assert MAX_ROWS == 1000


def test_a_missing_limit_is_added(reader: psycopg.Connection) -> None:
    assert count_rows(reader, approve("SELECT order_id FROM orders")) == MAX_ROWS


def test_a_higher_limit_is_lowered(reader: psycopg.Connection) -> None:
    assert count_rows(reader, approve("SELECT order_id FROM orders LIMIT 5000")) == MAX_ROWS


def test_a_lower_limit_is_kept(reader: psycopg.Connection) -> None:
    assert count_rows(reader, approve("SELECT order_id FROM orders LIMIT 10")) == 10


def test_a_union_gets_one_limit_for_the_whole_result(reader: psycopg.Connection) -> None:
    sql = approve("SELECT order_id FROM orders UNION ALL SELECT order_id FROM order_items")
    assert count_rows(reader, sql) == MAX_ROWS


@pytest.mark.parametrize(
    "sql",
    [
        # One way to limit rows: LIMIT with a whole number. The reason tells the model to write it that way.
        "SELECT order_id FROM orders LIMIT ALL",
        "SELECT order_id FROM orders LIMIT (SELECT 5000)",
        "SELECT order_id FROM orders FETCH FIRST 5000 ROWS ONLY",
    ],
)
def test_a_limit_that_is_not_a_whole_number_is_rejected(sql: str) -> None:
    reject(sql)


# --- Fail closed ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "   ",
        "-- only a comment",
        "SELECT FROM WHERE",
        "SELECT 'unclosed",
        "SELEC order_id FROM orders",
    ],
)
def test_sql_that_cannot_be_parsed_is_rejected(sql: str) -> None:
    reject(sql)


# --- Real business questions (docs/business-questions.md) ----------------------------------

BUSINESS_QUERIES = {
    "revenue in October 2017": """
        SELECT SUM(oi.price) AS revenue
        FROM order_items AS oi
        JOIN orders AS o ON o.order_id = oi.order_id
        WHERE o.order_status = 'delivered'
          AND o.order_purchase_timestamp >= DATE '2017-10-01'
          AND o.order_purchase_timestamp < DATE '2017-11-01'
    """,
    "revenue by customer region in 2017": """
        SELECT r.region, SUM(oi.price) AS revenue
        FROM order_items AS oi
        JOIN orders AS o ON o.order_id = oi.order_id
        JOIN customers AS c ON c.customer_id = o.customer_id
        JOIN regions AS r ON r.state_code = c.customer_state
        WHERE o.order_status = 'delivered'
          AND EXTRACT(YEAR FROM o.order_purchase_timestamp) = 2017
        GROUP BY r.region
        ORDER BY revenue DESC
    """,
    "monthly revenue from January to August 2018": """
        SELECT DATE_TRUNC('month', o.order_purchase_timestamp) AS month, SUM(oi.price) AS revenue
        FROM order_items AS oi
        JOIN orders AS o ON o.order_id = oi.order_id
        WHERE o.order_status = 'delivered'
          AND o.order_purchase_timestamp >= DATE '2018-01-01'
          AND o.order_purchase_timestamp < DATE '2018-09-01'
        GROUP BY 1
        ORDER BY 1
    """,
    "top 5 categories by revenue": """
        SELECT p.product_category_name, SUM(oi.price) AS revenue
        FROM order_items AS oi
        JOIN orders AS o ON o.order_id = oi.order_id
        JOIN products AS p ON p.product_id = oi.product_id
        WHERE o.order_status = 'delivered'
        GROUP BY p.product_category_name
        ORDER BY revenue DESC
        LIMIT 5
    """,
    "active customers": """
        SELECT COUNT(DISTINCT c.customer_unique_id) AS active_customers
        FROM orders AS o
        JOIN customers AS c ON c.customer_id = o.customer_id
        WHERE o.order_status = 'delivered'
          AND o.order_purchase_timestamp >= DATE '2018-08-31' - INTERVAL '90 days'
          AND o.order_purchase_timestamp < DATE '2018-08-31' + INTERVAL '1 day'
    """,
    "average order value by customer region": """
        SELECT r.region, ROUND(SUM(oi.price) / COUNT(DISTINCT o.order_id), 2) AS average_order_value
        FROM order_items AS oi
        JOIN orders AS o ON o.order_id = oi.order_id
        JOIN customers AS c ON c.customer_id = o.customer_id
        JOIN regions AS r ON r.state_code = c.customer_state
        WHERE o.order_status = 'delivered'
        GROUP BY r.region
    """,
    "10 categories with the lowest review score": """
        SELECT p.product_category_name, ROUND(AVG(rv.review_score), 2) AS average_review_score
        FROM order_reviews AS rv
        JOIN order_items AS oi ON oi.order_id = rv.order_id
        JOIN products AS p ON p.product_id = oi.product_id
        GROUP BY p.product_category_name
        ORDER BY average_review_score ASC
        LIMIT 10
    """,
    "August 2018 compared with August 2017": """
        WITH august AS (
            SELECT EXTRACT(YEAR FROM o.order_purchase_timestamp) AS year, SUM(oi.price) AS revenue
            FROM order_items AS oi
            JOIN orders AS o ON o.order_id = oi.order_id
            WHERE o.order_status = 'delivered'
              AND EXTRACT(MONTH FROM o.order_purchase_timestamp) = 8
              AND EXTRACT(YEAR FROM o.order_purchase_timestamp) IN (2017, 2018)
            GROUP BY 1
        )
        SELECT year, revenue FROM august ORDER BY year
    """,
}


@pytest.mark.parametrize("question", BUSINESS_QUERIES)
def test_business_queries_pass_and_give_the_same_answer(reader: psycopg.Connection, question: str) -> None:
    # The validator rewrites the query (it adds the LIMIT). The answer must not change.
    original = BUSINESS_QUERIES[question]
    validated = approve(original)
    expected = reader.execute(original).fetchall()
    assert expected, "the original query should return rows"
    assert sorted(reader.execute(validated).fetchall(), key=str) == sorted(expected, key=str)
