"""The real Olist semantic layer matches the database and hides personal data (issue #12).

Written before the content: the YAML file and render_for_model must make these pass.
"""

from datetime import date

import psycopg
import pytest

from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, SemanticLayer, load_semantic_layer, render_for_model

APPROVED_METRICS = {
    "revenue",
    "order_count",
    "customer_count",
    "active_customers",
    "units_sold",
    "average_order_value",
    "average_review_score",
}


@pytest.fixture(scope="module")
def layer() -> SemanticLayer:
    return load_semantic_layer(SEMANTIC_LAYER_PATH)


def columns_in_file(layer: SemanticLayer) -> dict[tuple[str, str], bool]:
    """(table, column) -> personal, for every column the file describes."""
    return {(table.name, column.name): column.personal for table in layer.tables for column in table.columns}


def test_the_real_file_loads_with_the_approved_reference_date(layer: SemanticLayer) -> None:
    assert layer.reference_date == date(2018, 8, 31)


def test_it_has_the_approved_metrics(layer: SemanticLayer) -> None:
    assert {metric.name for metric in layer.metrics} == APPROVED_METRICS


def test_it_describes_exactly_the_tables_and_columns_of_the_database(
    layer: SemanticLayer, owner: psycopg.Connection
) -> None:
    in_database = set(
        owner.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name <> 'alembic_version'
            """
        ).fetchall()
    )
    assert set(columns_in_file(layer)) == in_database


def test_the_file_and_the_reader_grants_agree(layer: SemanticLayer, owner: psycopg.Connection) -> None:
    # Personal columns must be closed to the reader; every other column must be open (ADR 0005).
    mismatches = []
    for (table, column), personal in columns_in_file(layer).items():
        readable = owner.execute(
            "SELECT has_column_privilege('copilot_reader', %s, %s, 'SELECT')", (table, column)
        ).fetchone()[0]
        if readable == personal:
            mismatches.append(f"{table}.{column} (personal={personal}, readable={readable})")
    assert mismatches == []


def test_the_text_for_the_model_never_mentions_a_personal_column(layer: SemanticLayer) -> None:
    text = render_for_model(layer)
    personal = [column for (_, column), is_personal in columns_in_file(layer).items() if is_personal]
    assert personal, "the file should mark the personal columns"
    for column in personal:
        assert column not in text


def test_the_text_for_the_model_has_every_other_column_and_metric(layer: SemanticLayer) -> None:
    text = render_for_model(layer)
    for (table, column), personal in columns_in_file(layer).items():
        if not personal:
            assert f"{table}.{column}" in text
    for metric in layer.metrics:
        assert metric.name in text


def test_the_text_for_the_model_uses_the_real_reference_date(layer: SemanticLayer) -> None:
    text = render_for_model(layer)
    assert "2018-08-31" in text
    assert "{reference_date}" not in text


# --- Issue #36: the fixes from the eval runs -------------------------------------


@pytest.mark.parametrize(
    "phrases",
    [
        ["last month", "calendar month before"],
        ["state", "two-letter code"],
        ["one row", "one column per period"],
        # A later run turned monthly revenue into one row with a column per month.
        ["series over time", "one row per period"],
    ],
    ids=["last month", "states", "period comparisons", "series over time"],
)
def test_the_conventions_answer_what_the_eval_runs_got_wrong(layer: SemanticLayer, phrases: list[str]) -> None:
    conventions = " ".join(layer.conventions).lower()
    for phrase in phrases:
        assert phrase in conventions


def test_the_review_metric_shows_how_to_count_each_review_once_per_category(layer: SemanticLayer) -> None:
    # The first run averaged over the join with order_items: one review counted once per unit.
    metric = next(metric for metric in layer.metrics if metric.name == "average_review_score")

    assert "SELECT DISTINCT" in metric.description
    assert "order_reviews.review_id" in metric.description


def test_the_review_metric_counts_every_review_whatever_the_order_status(layer: SemanticLayer) -> None:
    # Decided on 2026-12-14 (issue #36): a bad review of a canceled order is still a bad review.
    # A later run filtered delivered orders by analogy with revenue, so the description says it.
    metric = next(metric for metric in layer.metrics if metric.name == "average_review_score")

    assert metric.filters == []
    assert "whatever the order status" in metric.description
