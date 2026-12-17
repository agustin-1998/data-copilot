"""Scoring an eval: the agent's result set against the gold query's (issue #20, ADR 0010).

Written before the implementation: data_copilot.evals.scoring must make these pass.
No database: every test builds the two results by hand.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest

from data_copilot.core.executor import QueryResult
from data_copilot.evals.scoring import score_result

# Most tests start from this gold result: revenue by customer region.
GOLD = QueryResult(
    columns=["region", "revenue"],
    rows=[
        ("Southeast", Decimal("3000.25")),
        ("South", Decimal("2000.50")),
        ("Northeast", Decimal("1000.75")),
    ],
)


def result(columns: list[str], rows: list[tuple]) -> QueryResult:
    return QueryResult(columns=columns, rows=rows)


def test_the_same_result_passes() -> None:
    score = score_result(GOLD, GOLD, ordered=False)

    assert score.passed
    assert score.reason == ""


# --- Columns ----------------------------------------------------------------


def test_column_names_do_not_matter() -> None:
    actual = result(["customer_region", "total_sales"], GOLD.rows)

    assert score_result(GOLD, actual, ordered=False).passed


def test_column_order_does_not_matter() -> None:
    actual = result(["revenue", "region"], [(revenue, region) for region, revenue in GOLD.rows])

    assert score_result(GOLD, actual, ordered=False).passed


def test_an_extra_column_is_allowed() -> None:
    actual = result(["region", "orders", "revenue"], [(region, 7, revenue) for region, revenue in GOLD.rows])

    assert score_result(GOLD, actual, ordered=False).passed


def test_a_missing_column_fails_and_the_reason_names_it() -> None:
    actual = result(["region"], [(region,) for region, _ in GOLD.rows])

    score = score_result(GOLD, actual, ordered=False)

    assert not score.passed
    assert "revenue" in score.reason


def test_one_column_cannot_stand_for_two_expected_columns() -> None:
    gold = result(["orders", "delivered_orders"], [(5, 5)])
    actual = result(["orders"], [(5,)])

    assert not score_result(gold, actual, ordered=False).passed


def test_columns_with_the_same_values_are_paired_by_whole_rows() -> None:
    # Both revenue columns hold the values 10 and 20, so only the whole rows tell
    # which agent column is 2017 and which is 2018.
    gold = result(["region", "revenue_2017", "revenue_2018"], [("South", 10, 20), ("North", 20, 10)])
    actual = result(["region", "rev_2018", "rev_2017"], [("South", 20, 10), ("North", 10, 20)])

    assert score_result(gold, actual, ordered=False).passed


# --- Values -----------------------------------------------------------------


def test_a_wrong_value_fails() -> None:
    actual = result(GOLD.columns, [GOLD.rows[0], ("South", Decimal("2999.99")), GOLD.rows[2]])

    assert not score_result(GOLD, actual, ordered=False).passed


def test_values_must_stay_on_the_same_row() -> None:
    # Each column holds the right values, but the revenues sit next to the wrong regions.
    actual = result(
        GOLD.columns,
        [
            ("Southeast", Decimal("2000.50")),
            ("South", Decimal("3000.25")),
            ("Northeast", Decimal("1000.75")),
        ],
    )

    assert not score_result(GOLD, actual, ordered=False).passed


def test_numbers_are_rounded_to_2_decimals() -> None:
    gold = result(["average_order_value"], [(Decimal("137.7542"),)])
    actual = result(["aov"], [(Decimal("137.75"),)])

    assert score_result(gold, actual, ordered=False).passed


def test_a_difference_left_after_rounding_fails() -> None:
    gold = result(["average_order_value"], [(Decimal("137.75"),)])
    actual = result(["aov"], [(Decimal("137.76"),)])

    assert not score_result(gold, actual, ordered=False).passed


def test_a_decimal_and_a_float_with_the_same_value_match() -> None:
    # The float 2.675 is stored as 2.67499999..., so it must round as the 2.675 it prints.
    gold = result(["revenue"], [(Decimal("1000.50"),), (Decimal("2.675"),)])
    actual = result(["revenue"], [(1000.5,), (2.675,)])

    assert score_result(gold, actual, ordered=False).passed


def test_an_integer_and_a_decimal_with_the_same_value_match() -> None:
    # COUNT returns an integer; SUM over counts returns a numeric.
    gold = result(["orders"], [(96478,)])
    actual = result(["orders"], [(Decimal(96478),)])

    assert score_result(gold, actual, ordered=False).passed


def test_null_equals_null() -> None:
    gold = result(["category", "units"], [(None, 3), ("toys", 5)])
    actual = result(["category", "units"], [(None, 3), ("toys", 5)])

    assert score_result(gold, actual, ordered=False).passed


def test_null_is_not_zero() -> None:
    gold = result(["revenue"], [(None,)])
    actual = result(["revenue"], [(0,)])

    assert not score_result(gold, actual, ordered=False).passed


# --- Months (issue #36) ----------------------------------------------------

# A gold query groups by DATE_TRUNC('month', ...), which returns the first instant of
# each month. The agent may label the same month as text with TO_CHAR(..., 'YYYY-MM').
MONTHLY = QueryResult(
    columns=["month", "revenue"],
    rows=[
        (datetime(2018, 1, 1), Decimal("100.00")),
        (datetime(2018, 2, 1), Decimal("200.00")),
    ],
)


def test_a_month_as_text_matches_the_first_instant_of_that_month() -> None:
    actual = result(["month", "revenue"], [("2018-01", Decimal("100.00")), ("2018-02", Decimal("200.00"))])

    assert score_result(MONTHLY, actual, ordered=True).passed


def test_a_month_as_text_matches_a_date_on_the_first_of_that_month() -> None:
    gold = result(["month", "revenue"], [(date(2018, 1, 1), Decimal("100.00"))])
    actual = result(["month", "revenue"], [("2018-01", Decimal("100.00"))])

    assert score_result(gold, actual, ordered=False).passed


def test_months_as_timestamps_on_both_sides_still_match() -> None:
    assert score_result(MONTHLY, MONTHLY, ordered=True).passed


def test_a_month_as_text_must_be_the_same_month() -> None:
    actual = result(["month", "revenue"], [("2018-02", Decimal("100.00")), ("2018-03", Decimal("200.00"))])

    assert not score_result(MONTHLY, actual, ordered=True).passed


def test_months_as_text_keep_the_order_of_an_ordered_case() -> None:
    actual = result(["month", "revenue"], [("2018-02", Decimal("200.00")), ("2018-01", Decimal("100.00"))])

    assert not score_result(MONTHLY, actual, ordered=True).passed


@pytest.mark.parametrize(
    "gold_value",
    [datetime(2018, 1, 15), datetime(2018, 1, 1, 10, 30), date(2018, 1, 15)],
    ids=["another day", "a later time on the first", "a date on another day"],
)
def test_only_the_first_instant_of_a_month_stands_for_the_month(gold_value: date) -> None:
    gold = result(["purchased_at", "revenue"], [(gold_value, Decimal("100.00"))])
    actual = result(["purchased_at", "revenue"], [("2018-01", Decimal("100.00"))])

    assert not score_result(gold, actual, ordered=False).passed


@pytest.mark.parametrize("label", ["2018-01-01", "January 2018", "01/2018", "2018-1"])
def test_only_the_year_and_month_format_is_read_as_a_month(label: str) -> None:
    gold = result(["month", "revenue"], [(datetime(2018, 1, 1), Decimal("100.00"))])
    actual = result(["month", "revenue"], [(label, Decimal("100.00"))])

    assert not score_result(gold, actual, ordered=False).passed


# --- Rows -------------------------------------------------------------------


def test_row_order_does_not_matter_by_default() -> None:
    actual = result(GOLD.columns, list(reversed(GOLD.rows)))

    assert score_result(GOLD, actual, ordered=False).passed


def test_row_order_matters_when_the_case_is_ordered() -> None:
    actual = result(GOLD.columns, list(reversed(GOLD.rows)))

    score = score_result(GOLD, actual, ordered=True)

    assert not score.passed
    assert "order" in score.reason


def test_an_ordered_case_passes_with_the_same_order() -> None:
    assert score_result(GOLD, GOLD, ordered=True).passed


def test_a_duplicated_row_fails() -> None:
    # What a bad join does: the same rows, one of them twice.
    actual = result(GOLD.columns, [*GOLD.rows, GOLD.rows[0]])

    score = score_result(GOLD, actual, ordered=False)

    assert not score.passed
    assert "row" in score.reason


# --- Empty results ----------------------------------------------------------


def test_two_empty_results_match() -> None:
    gold = result(["revenue"], [])
    actual = result(["total"], [])

    assert score_result(gold, actual, ordered=False).passed


def test_an_empty_result_fails_when_rows_were_expected() -> None:
    actual = result(GOLD.columns, [])

    assert not score_result(GOLD, actual, ordered=False).passed


def test_rows_fail_when_an_empty_result_was_expected() -> None:
    gold = result(GOLD.columns, [])

    assert not score_result(gold, GOLD, ordered=False).passed
