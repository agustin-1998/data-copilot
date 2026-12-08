"""The agent graph: write SQL, validate it, run it, answer (issue #16).

Written before the graph. A scripted chat model stands in for the real one, so
the tests never call a provider (ADR 0008): it returns the replies each test
gives it, in order, and records every prompt, so the tests can check what the
model saw. The SQL runs on the real database.

Issue #24 adds a pause before expensive queries (ADR 0011): the graph asks
Postgres for the EXPLAIN cost and, above the threshold, waits for a human with
LangGraph's interrupt(). The graph keeps its state in a checkpointer, so every
question runs on its own thread_id, and a resume with that id continues it.
"""

from decimal import Decimal
from functools import partial
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import Field

from data_copilot.agent.graph import (
    QUERY_FAILED,
    QUERY_NOT_APPROVED,
    QUERY_TIMED_OUT,
    REJECTED_TWICE,
    build_graph,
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


class ScriptedModel(BaseChatModel):
    """A fake chat model: returns the scripted replies in order and records each prompt."""

    replies: list[str]
    prompts: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        self.prompts.append("\n".join(message.text for message in messages))
        if len(self.prompts) > len(self.replies):
            raise AssertionError("the model was called more times than the test expected")
        reply = AIMessage(content=self.replies[len(self.prompts) - 1])
        return ChatResult(generations=[ChatGeneration(message=reply)])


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


def new_thread() -> RunnableConfig:
    """A config with a new thread_id: the checkpointer keeps each question's state under its own id."""
    return {"configurable": {"thread_id": str(uuid4())}}


def ask(
    replies: list[str], run: Any = run_query, estimate: Any = estimate_cost
) -> tuple[dict[str, Any], ScriptedModel]:
    """Run the graph on QUESTION with a scripted model; return the final state and the model."""
    model = ScriptedModel(replies=replies)
    graph = build_graph(model, LAYER, run=run, estimate=estimate)
    return graph.invoke({"question": QUESTION}, new_thread()), model


def pause(
    replies: list[str], run: Any = run_query, estimate: Any = estimate_cost
) -> tuple[CompiledStateGraph, RunnableConfig, dict[str, Any], ScriptedModel]:
    """Like ask, but also return the graph and the thread, so the test can resume a paused question."""
    model = ScriptedModel(replies=replies)
    graph = build_graph(model, LAYER, run=run, estimate=estimate)
    thread = new_thread()
    return graph, thread, graph.invoke({"question": QUESTION}, thread), model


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

    result = graph.invoke(Command(resume=True), thread)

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
    assert graph.get_state(thread).next == ("approval",)


def test_an_approved_query_runs_and_answers() -> None:
    spy = RunSpy()
    graph, thread, paused, model = pause([REVENUE_SQL, ANSWER], run=spy, estimate=expensive)

    result = graph.invoke(Command(resume=True), thread)

    assert result["answer"] == ANSWER
    assert result["rows"] == [(Decimal("648247.65"),)]
    assert spy.calls == [paused["sql"]]
    assert len(model.prompts) == 2


def test_a_rejected_query_stops_with_a_clear_message_and_runs_nothing() -> None:
    spy = RunSpy()
    graph, thread, _, model = pause([REVENUE_SQL], run=spy, estimate=expensive)

    result = graph.invoke(Command(resume=False), thread)

    assert result["error"] == QUERY_NOT_APPROVED
    assert spy.calls == []
    assert len(model.prompts) == 1  # the model is not asked to answer
    assert "answer" not in result
    assert graph.get_state(thread).next == ()


def test_each_question_keeps_its_own_pause() -> None:
    other_question = "What were our sales in October 2017?"
    model = ScriptedModel(replies=[REVENUE_SQL, REVENUE_SQL, ANSWER])
    graph = build_graph(model, LAYER, estimate=expensive)
    first, second = new_thread(), new_thread()
    graph.invoke({"question": QUESTION}, first)
    graph.invoke({"question": other_question}, second)

    result = graph.invoke(Command(resume=True), first)

    assert result["answer"] == ANSWER
    waiting = graph.get_state(second)
    assert waiting.next == ("approval",)
    assert waiting.values["question"] == other_question
    assert "answer" not in waiting.values
