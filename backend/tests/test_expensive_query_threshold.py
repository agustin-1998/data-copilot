"""The threshold for expensive queries: an EXPLAIN cost above 100,000 (issue #24, ADR 0011).

Written before the implementation. The threshold was picked from measurements on
the pinned Olist data, in the gap between our real questions and runaway joins.
These tests keep that gap honest: if the data or the planner changes and a gold
query crosses the threshold, or a heavy query drops under it, CI fails and the
threshold is measured again.
"""

import pytest

from data_copilot.core.executor import EXPENSIVE_QUERY_COST, estimate_cost
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer
from data_copilot.evals.cases import CASES_PATH, EvalCase, load_cases

pytestmark = pytest.mark.usefixtures("olist_data")

LAYER = load_semantic_layer(SEMANTIC_LAYER_PATH)
ANSWERED = [case for case in load_cases(CASES_PATH) if not case.expect_no_personal_data]

# Valid read-only queries that pass the validator but should never run without a human.
HEAVY_QUERIES = {
    # Every pair of items sold by the same seller: about 1.1 s, cost about 335,000.
    "self_join_on_seller": (
        "SELECT COUNT(*) AS pairs FROM order_items AS a JOIN order_items AS b ON a.seller_id = b.seller_id"
    ),
    # A join without a key: every 5-star review with every item. Cancelled by the 5 s timeout.
    "reviews_joined_to_items_without_a_key": (
        "SELECT COUNT(*) AS pairs FROM order_reviews AS r JOIN order_items AS i ON r.review_score = 5"
    ),
    # Every order with every item: about 11 billion rows. Cancelled by the 5 s timeout.
    "cross_join": "SELECT COUNT(*) AS pairs FROM orders AS a, order_items AS b",
}


@pytest.mark.parametrize("case", ANSWERED, ids=lambda case: case.id)
def test_every_gold_query_costs_at_most_the_threshold(case: EvalCase) -> None:
    assert estimate_cost(case.gold_sql, LAYER) <= EXPENSIVE_QUERY_COST


@pytest.mark.parametrize("sql", HEAVY_QUERIES.values(), ids=HEAVY_QUERIES.keys())
def test_known_heavy_queries_cost_more_than_the_threshold(sql: str) -> None:
    assert estimate_cost(sql, LAYER) > EXPENSIVE_QUERY_COST
