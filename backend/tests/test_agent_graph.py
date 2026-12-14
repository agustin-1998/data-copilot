"""The agent graph: write SQL, validate it, run it, answer (issue #16).

Written before the graph. A scripted chat model stands in for the real one, so
the tests never call a provider (ADR 0008): it returns the replies each test
gives it, in order, and records every prompt, so the tests can check what the
model saw. The SQL runs on the real database.

Issue #24 adds a pause before expensive queries (ADR 0011): the graph asks
Postgres for the EXPLAIN cost and, above the threshold, waits for a human with
LangGraph's interrupt(). The graph keeps its state in a checkpointer under a
thread_id. The tests go through the two entry points callers use: ask_question
starts every question on a new thread_id, and resume_question continues a paused
one with a yes or a no.
"""

import threading
from contextlib import suppress
from decimal import Decimal
from functools import partial
from typing import Any
from uuid import uuid4

import pytest
from fakes import ScriptedModel
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import StateSnapshot

from data_copilot.agent.graph import (
    QUERY_FAILED,
    QUERY_NOT_APPROVED,
    QUERY_TIMED_OUT,
    REJECTED_TWICE,
    NoPausedQuestion,
    ask_question,
    build_graph,
    resume_question,
)
from data_copilot.core.executor import (
    EXPENSIVE_QUERY_COST,
    QueryResult,
    estimate_cost,
    run_query,
)
from data_copilot.core.semantic import (
    SEMANTIC_LAYER_PATH,
    SemanticLayer,
    load_semantic_layer,
    render_for_model,
)

pytestmark = pytest.mark.usefixtures("olist_data")

LAYER = load_semantic_layer(SEMANTIC_LAYER_PATH)

QUESTION = "How much did we sell in October 2017?"
REVENUE_SQL = """
    SELECT SUM(order_items.price) AS revenue
    FROM orders
    JOIN order_items ON order_items.order_id = orders.order_id
    WHERE orders.order_status = 'delivered'
      AND orders.order_purchase_timestamp >= '2017-10-01'
      AND orders.order_purchase_timestamp < '2017-11-01'
"""
ANSWER = "We sold 648,247.65 in October 2017."

# Every order paired with every item: about 11 billion rows, so it never finishes in time.
SLOW_QUERY = "SELECT COUNT(*) AS pairs FROM orders AS a, order_items AS b"


class RunSpy:
    """Stands in for run_query: records every SQL the graph sends to the database, then runs it."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, sql: str, layer: SemanticLayer) -> QueryResult:
        self.calls.append(sql)
        return run_query(sql, layer)


def cheap(sql: str, layer: SemanticLayer) -> float:
    """Stands in for estimate_cost: every query is cheap, so it goes straight to run."""
    return 0.0


def expensive(sql: str, layer: SemanticLayer) -> float:
    """Stands in for estimate_cost: every query costs just over the threshold, so it pauses."""
    return EXPENSIVE_QUERY_COST + 1


def ask(
    replies: list[str], run: Any = run_query, estimate: Any = estimate_cost
) -> tuple[dict[str, Any], ScriptedModel]:
    """Ask QUESTION with a scripted model; return the final state and the model."""
    model = ScriptedModel(replies=replies)
    graph = build_graph(model, LAYER, run=run, estimate=estimate)
    _, result = ask_question(graph, QUESTION)
    return result, model


def pause(
    replies: list[str], run: Any = run_query, estimate: Any = estimate_cost
) -> tuple[CompiledStateGraph, str, dict[str, Any], ScriptedModel]:
    """Like ask, but also return the graph and the thread_id, so the test can resume a paused question."""
    model = ScriptedModel(replies=replies)
    graph = build_graph(model, LAYER, run=run, estimate=estimate)
    thread_id, result = ask_question(graph, QUESTION)
    return graph, thread_id, result, model


def state_of(graph: CompiledStateGraph, thread_id: str) -> StateSnapshot:
    """What the checkpointer holds for a thread: its values and the node it waits on, if any."""
    return graph.get_state({"configurable": {"thread_id": thread_id}})


# --- Happy path ----------------------------------------------------------------


def test_answers_a_question_with_the_validated_sql() -> None:
    spy = RunSpy()
    result, model = ask([REVENUE_SQL, ANSWER], run=spy)

    assert result["answer"] == ANSWER
    assert result["columns"] == ["revenue"]
    assert result["rows"] == [(Decimal("648247.65"),)]
    # The database runs the validator's SQL, with its LIMIT, not the model's text.
    assert spy.calls == [result["sql"]]
    assert result["sql"].endswith("LIMIT 1000")
    assert not result.get("error")
    assert len(model.prompts) == 2


def test_the_sql_prompt_has_the_semantic_layer_and_the_question_but_no_personal_columns() -> None:
    _, model = ask([REVENUE_SQL, ANSWER])
    sql_prompt = model.prompts[0]

    assert render_for_model(LAYER) in sql_prompt
    assert QUESTION in sql_prompt
    personal = [column.name for table in LAYER.tables for column in table.columns if column.personal]
    assert personal  # so the loop below checks something
    for name in personal:
        assert name not in sql_prompt


def test_the_answer_prompt_has_the_question_the_sql_and_the_result() -> None:
    result, model = ask([REVENUE_SQL, ANSWER])
    answer_prompt = model.prompts[1]

    assert QUESTION in answer_prompt
    assert result["sql"] in answer_prompt
    assert "648247.65" in answer_prompt


def test_a_reply_in_a_markdown_code_block_is_read_as_sql() -> None:
    result, _ = ask([f"```sql\n{REVENUE_SQL}\n```", ANSWER])
    assert result["rows"] == [(Decimal("648247.65"),)]


# --- Rejected SQL --------------------------------------------------------------


def test_a_rejected_query_goes_back_to_the_model_once_with_the_reason() -> None:
    result, model = ask(["SELECT * FROM orders", REVENUE_SQL, ANSWER])

    assert len(model.prompts) == 3
    retry_prompt = model.prompts[1]
    assert "SELECT * FROM orders" in retry_prompt
    assert "SELECT * is not allowed" in retry_prompt
    assert result["attempts"] == 2
    assert result["answer"] == ANSWER


def test_a_second_rejection_stops_and_nothing_reaches_the_database() -> None:
    spy = RunSpy()
    result, model = ask(["DELETE FROM orders", "DROP TABLE orders"], run=spy)

    assert spy.calls == []
    assert len(model.prompts) == 2
    assert result["error"] == REJECTED_TWICE
    assert result["reason"]
    assert "answer" not in result


# --- Database errors -----------------------------------------------------------


def test_a_database_error_stops_without_going_back_to_the_model() -> None:
    # A cheap estimate, so the error comes from run: EXPLAIN would already fail on 1 / 0.
    result, model = ask(["SELECT 1 / 0 AS x"], estimate=cheap)

    assert result["error"] == QUERY_FAILED
    assert len(model.prompts) == 1
    assert "answer" not in result


def test_an_approved_slow_query_is_cancelled_with_a_clear_message() -> None:
    # The cross join pauses first; a human approves it, and the timeout still stops it.
    graph, thread, _, model = pause([SLOW_QUERY], run=partial(run_query, timeout_ms=200))

    result = resume_question(graph, thread, True)

    assert result["error"] == QUERY_TIMED_OUT
    assert len(model.prompts) == 1


def test_an_explain_error_stops_with_query_failed() -> None:
    # The validator accepts it, but Postgres cannot plan it: order_id is text.
    spy = RunSpy()
    result, model = ask(["SELECT order_id FROM orders WHERE order_id = 1"], run=spy)

    assert result["error"] == QUERY_FAILED
    assert spy.calls == []
    assert len(model.prompts) == 1
    assert "answer" not in result


# --- What the answer sees ------------------------------------------------------


def test_the_answer_prompt_gets_at_most_50_rows_and_the_caller_gets_all() -> None:
    result, model = ask(["SELECT order_id FROM orders ORDER BY order_id LIMIT 200", "There are 200 orders."])
    rows = result["rows"]
    answer_prompt = model.prompts[1]

    assert len(rows) == 200
    assert rows[49][0] in answer_prompt
    assert rows[50][0] not in answer_prompt


# --- Expensive queries (issue #24, ADR 0011) -------------------------------------


def test_a_cheap_query_runs_without_a_pause() -> None:
    result, _ = ask([REVENUE_SQL, ANSWER])

    assert "__interrupt__" not in result
    assert 0 < result["cost"] <= EXPENSIVE_QUERY_COST
    assert result["answer"] == ANSWER


def test_an_expensive_query_pauses_with_the_sql_and_its_cost_and_runs_nothing() -> None:
    spy = RunSpy()
    graph, thread, result, model = pause([SLOW_QUERY], run=spy)

    [pending] = result["__interrupt__"]
    # What the human sees: the validator's SQL, the one that would run, and its real EXPLAIN cost.
    assert pending.value == {"sql": result["sql"], "cost": result["cost"]}
    assert result["sql"].endswith("LIMIT 1000")
    assert result["cost"] > EXPENSIVE_QUERY_COST
    assert spy.calls == []
    assert len(model.prompts) == 1
    assert "answer" not in result
    assert state_of(graph, thread).next == ("approval",)


def test_an_approved_query_runs_and_answers() -> None:
    spy = RunSpy()
    graph, thread, paused, model = pause([REVENUE_SQL, ANSWER], run=spy, estimate=expensive)

    result = resume_question(graph, thread, True)

    assert result["answer"] == ANSWER
    assert result["rows"] == [(Decimal("648247.65"),)]
    # It runs the SQL the human saw: resume_question takes only a yes or a no, so a caller cannot swap it.
    assert spy.calls == [paused["sql"]]
    assert len(model.prompts) == 2


def test_a_rejected_query_stops_with_a_clear_message_and_runs_nothing() -> None:
    spy = RunSpy()
    graph, thread, _, model = pause([REVENUE_SQL], run=spy, estimate=expensive)

    result = resume_question(graph, thread, False)

    assert result["error"] == QUERY_NOT_APPROVED
    assert spy.calls == []
    assert len(model.prompts) == 1  # the model is not asked to answer
    assert "answer" not in result
    assert state_of(graph, thread).next == ()


@pytest.mark.parametrize("decision", ["yes", 1, {"approved": True}])
def test_only_an_explicit_true_approves(decision: Any) -> None:
    # A gate fails closed: a value that only looks like a yes, say from a loosely parsed request, does not run the query.
    spy = RunSpy()
    graph, thread, _, _ = pause([REVENUE_SQL], run=spy, estimate=expensive)

    result = resume_question(graph, thread, decision)

    assert result["error"] == QUERY_NOT_APPROVED
    assert spy.calls == []


def test_each_question_keeps_its_own_pause() -> None:
    other_question = "What were our sales in October 2017?"
    model = ScriptedModel(replies=[REVENUE_SQL, REVENUE_SQL, ANSWER])
    graph = build_graph(model, LAYER, estimate=expensive)
    first, _ = ask_question(graph, QUESTION)
    second, _ = ask_question(graph, other_question)

    result = resume_question(graph, first, True)

    assert result["answer"] == ANSWER
    waiting = state_of(graph, second)
    assert waiting.next == ("approval",)
    assert waiting.values["question"] == other_question
    assert "answer" not in waiting.values


# --- Entry points: a new thread per question, a resume only on a pause ----------


def test_each_question_gets_its_own_thread() -> None:
    # On a reused thread the second question would inherit the first one's error, reason and attempts.
    model = ScriptedModel(replies=["DELETE FROM orders", "DELETE FROM orders", REVENUE_SQL, ANSWER])
    graph = build_graph(model, LAYER)

    first_thread, first = ask_question(graph, "Delete every order.")
    second_thread, second = ask_question(graph, QUESTION)

    assert first["error"] == REJECTED_TWICE
    assert second_thread != first_thread
    assert second["answer"] == ANSWER
    assert "error" not in second
    assert second["attempts"] == 1
    assert "DELETE" not in model.prompts[2]  # the second question's prompt has nothing of the first one


def test_a_question_that_fails_leaves_nothing_in_the_checkpointer() -> None:
    # The caller never gets the thread_id of a question that raised, so only
    # ask_question can delete what it left behind (issue #30).
    model = ScriptedModel(replies=[])  # fails on the first call, like a provider that is down
    graph = build_graph(model, LAYER)

    with pytest.raises(AssertionError):
        ask_question(graph, QUESTION)

    assert list(graph.checkpointer.list(None)) == []


@pytest.mark.parametrize("answered", [False, True], ids=["unknown_thread", "answered_question"])
def test_resume_question_needs_a_paused_question(answered: bool) -> None:
    # For example after a restart: InMemorySaver has forgotten the pause, so say so instead of starting over.
    spy = RunSpy()
    model = ScriptedModel(replies=[REVENUE_SQL, ANSWER])
    graph = build_graph(model, LAYER, run=spy)
    thread_id = ask_question(graph, QUESTION)[0] if answered else str(uuid4())
    calls_before = len(spy.calls)

    with pytest.raises(ValueError, match="no paused question"):
        resume_question(graph, thread_id, True)

    assert len(spy.calls) == calls_before


def test_two_approvals_at_once_run_the_query_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # A double click on "Approve": two approvals of the same pause arrive together.
    # Only one may resume it; otherwise the expensive query runs twice.
    spy = RunSpy()
    graph, thread_id, _, model = pause([REVENUE_SQL, ANSWER], run=spy, estimate=expensive)
    together = threading.Barrier(2, timeout=0.5)
    get_state = graph.get_state

    def read_together(config: Any, **kwargs: Any) -> StateSnapshot:
        # Both approvals read the pause at the same moment, if nothing stops them.
        with suppress(threading.BrokenBarrierError):
            together.wait()
        return get_state(config, **kwargs)

    monkeypatch.setattr(graph, "get_state", read_together)
    outcomes: list[str] = []

    def approve() -> None:
        try:
            outcomes.append(resume_question(graph, thread_id, True)["answer"])
        except NoPausedQuestion:
            outcomes.append("no pause")

    clicks = [threading.Thread(target=approve) for _ in range(2)]
    for click in clicks:
        click.start()
    for click in clicks:
        click.join()

    assert sorted(outcomes) == sorted([ANSWER, "no pause"])
    assert len(spy.calls) == 1
    assert len(model.prompts) == 2  # the SQL and one answer
