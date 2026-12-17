"""Eval scoring: does the agent's result hold the gold query's result? (issue #20, ADR 0010)

Execution accuracy on normalized result sets:

- Column names do not matter. Each gold column must match, by its values, its own
  column of the agent's result; extra agent columns are allowed.
- Numbers are rounded to 2 decimals on both sides, whatever their Python type.
- A date or timestamp at the first instant of a month becomes the text 'YYYY-MM', so
  DATE_TRUNC('month', ...) and TO_CHAR(..., 'YYYY-MM') name the same month (issue #36).
- Rows are compared as a multiset: order is ignored but repeats count. An ordered
  case also compares the order.

Plain code and no model, so the same two results always get the same score.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from itertools import product
from typing import Any

from data_copilot.core.executor import QueryResult

CENT = Decimal("0.01")


@dataclass(frozen=True)
class Score:
    passed: bool
    reason: str = ""  # why the case failed; empty when it passed


def score_result(expected: QueryResult, actual: QueryResult, *, ordered: bool) -> Score:
    """Compare the agent's result (actual) with the gold query's result (expected)."""
    if len(actual.rows) != len(expected.rows):
        return Score(False, f"row count: expected {len(expected.rows)}, got {len(actual.rows)}")

    gold_rows = _normalize_rows(expected.rows)
    agent_rows = _normalize_rows(actual.rows)
    gold_columns = _columns(gold_rows, len(expected.columns))
    agent_columns = _columns(agent_rows, len(actual.columns))

    # For each gold column, the agent columns that hold the same values (in any order).
    candidates = []
    for name, values in zip(expected.columns, gold_columns, strict=True):
        matches = [index for index, agent_values in enumerate(agent_columns) if agent_values == values]
        if not matches:
            return Score(False, f"no column matches expected column '{name}'")
        candidates.append(matches)

    # Columns with the same values can pair up in several ways, so try each pairing
    # until one gives the gold rows. One agent column cannot stand for two gold columns.
    found_unordered = False
    for pairing in product(*candidates):
        if len(set(pairing)) < len(pairing):
            continue
        projected = [tuple(row[index] for index in pairing) for row in agent_rows]
        if Counter(projected) != Counter(gold_rows):
            continue
        if not ordered or projected == gold_rows:
            return Score(True)
        found_unordered = True

    if found_unordered:
        return Score(False, "row order differs: the rows match but the case is ordered")
    return Score(False, "rows differ: the values are not paired as in the expected rows")


def _normalize_rows(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    return [tuple(_normalize(value) for value in row) for row in rows]


def _normalize(value: Any) -> Any:
    """Numbers become Decimals rounded to 2 decimals and months become 'YYYY-MM' text;
    anything else stays as it is."""
    if isinstance(value, float):
        # Through its text: the float 2.675 is stored as 2.67499..., and must round
        # like the 2.675 it prints, as the Decimal("2.675") from Postgres does.
        value = Decimal(repr(value))
    if isinstance(value, int | Decimal):
        return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
    if _is_first_instant_of_a_month(value):
        return f"{value.year:04d}-{value.month:02d}"
    return value


def _is_first_instant_of_a_month(value: Any) -> bool:
    # A datetime is also a date, so it must be midnight too.
    if not isinstance(value, date) or value.day != 1:
        return False
    return not isinstance(value, datetime) or value.time() == time()


def _columns(rows: list[tuple[Any, ...]], count: int) -> list[Counter]:
    """The values of each column as a multiset: order ignored, repeats counted."""
    return [Counter(row[index] for row in rows) for index in range(count)]
