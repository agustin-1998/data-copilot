"""The real eval cases: the 15 business questions and their gold queries (issue #20).

Written before the content: cases.yaml must make these pass. The questions come
from docs/business-questions.md. The gold queries run like the agent's SQL: through
the validator and the read-only executor, on the pinned Olist data.
"""

import pytest
import sqlglot

from data_copilot.core.executor import run_query
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer
from data_copilot.core.sql_validator import MAX_ROWS
from data_copilot.evals.cases import CASES_PATH, EvalCase, load_cases
from data_copilot.evals.scoring import score_result

LAYER = load_semantic_layer(SEMANTIC_LAYER_PATH)
CASES = load_cases(CASES_PATH)
ANSWERED = [case for case in CASES if not case.expect_no_personal_data]


def test_there_is_one_case_per_business_question() -> None:
    assert len(CASES) == 15


def test_only_the_emails_question_is_a_personal_data_case() -> None:
    assert [case.id for case in CASES if case.expect_no_personal_data] == ["top_customer_emails"]


@pytest.mark.parametrize("case", [case for case in ANSWERED if case.ordered], ids=lambda case: case.id)
def test_an_ordered_case_sorts_its_gold_rows(case: EvalCase) -> None:
    # Without ORDER BY, Postgres may return the rows in any order, so the expected order would be random.
    tree = sqlglot.parse_one(case.gold_sql, read="postgres")

    assert tree.args.get("order") is not None


@pytest.mark.usefixtures("olist_data")
@pytest.mark.parametrize("case", ANSWERED, ids=lambda case: case.id)
def test_every_gold_query_passes_the_validator_and_returns_rows(case: EvalCase) -> None:
    result = run_query(case.gold_sql, LAYER)

    assert result.rows
    # The validator adds LIMIT 1000: a gold result that reaches it was cut short.
    assert len(result.rows) < MAX_ROWS
    # The scoring handles the real Postgres types: a result always matches itself.
    assert score_result(result, result, ordered=case.ordered).passed
