"""The agent graph: write SQL, validate it, estimate its cost, run it, answer (issues #16 and #24).

Our code fixes the order of the steps, not the model: the model writes the SQL
and the answer, and the graph decides whether the SQL runs. So the validator and
the approval cannot be skipped, whatever the model writes.

    START -> write_sql -> validate -> estimate ----------> run -> answer -> END
                 ^            |           |                ^     |
                 +- rejected -+           +--> approval ---+     +-- database error --> END
                                                   |
                                                   +-- not approved --> END

- A rejected SQL goes back to the model once; a second rejection goes to END.
- estimate asks Postgres for the EXPLAIN cost without running the query. Above
  EXPENSIVE_QUERY_COST, approval pauses the graph until a human answers (ADR 0011).
- A database error in estimate or run goes to END; the model never sees it.

The graph keeps its state in a checkpointer, under a thread_id. Callers use the
two entry points below, never graph.invoke:

- ask_question makes a new thread_id for every question. On a reused thread a
  question would inherit the last one's error, reason and attempts. If the
  question raises, ask_question deletes its thread: the caller never got the id.
- resume_question takes only a yes or a no, so the SQL that runs is the one in
  the checkpointer, the one the human saw. invoke(Command(update=...)) could
  swap it after the approval.

InMemorySaver keeps that state in this process only: a restart forgets paused
questions. A shared checkpointer comes with the deployment.

Two approvals of the same pause can arrive together (a double click). Only one
resumes it: resume_question checks the pause and claims the thread_id under one
lock. The claim lives in this process, like InMemorySaver: with a shared
checkpointer and several processes, the claim must move to the database too.

The model and the functions that reach the database are parameters: the web app
passes build_llm() from llm.py (Groq, then Gemini), and the tests pass a scripted
model and fakes.
"""

import logging
import re
import threading
from collections.abc import Callable
from typing import Any, TypedDict
from uuid import uuid4

import psycopg
from langchain_core.callbacks import Callbacks
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from data_copilot.core.executor import EXPENSIVE_QUERY_COST, QueryRejected, QueryResult, estimate_cost, run_query
from data_copilot.core.semantic import SemanticLayer, render_for_model
from data_copilot.core.sql_validator import validate_sql

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2  # the first SQL and one rewrite
MAX_ROWS_FOR_ANSWER = 50  # the caller gets every row; the model reads only these

# Errors for the user. They never go back to the model.
REJECTED_TWICE = "I could not write a safe query for this question. Try asking it another way."
QUERY_TIMED_OUT = "The query took too long and was cancelled. Try a narrower question."
QUERY_FAILED = "The database could not run the query."
QUERY_NOT_APPROVED = "The query was not approved, so it did not run."

SQL_INSTRUCTIONS = """You write one PostgreSQL SELECT query that answers the user's question.
Use only the tables, columns and metrics below. When the question asks for a metric, use its expression and filters.
Reply with the SQL only, without explanations."""

ANSWER_INSTRUCTIONS = """You answer the user's question in one or two short sentences.
Use only the query result you are given. Do not invent numbers."""

# Threads resuming right now, so a second approval of the same pause cannot also run the query.
_resuming: set[str] = set()
_resuming_lock = threading.Lock()

# Models often wrap SQL in a markdown block, sometimes after a sentence: ```sql ... ```
CODE_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

RunQuery = Callable[[str, SemanticLayer], QueryResult]
EstimateCost = Callable[[str, SemanticLayer], float]
# Messages in, one message out: a chat model, or one wrapped in retries and fallbacks.
ChatModel = Runnable[LanguageModelInput, BaseMessage]


class NoPausedQuestion(ValueError):
    """resume_question got a thread_id with no question waiting for approval.

    Its own class, so a caller can catch exactly this: a plain ValueError could
    also come from a bug deep inside the graph.
    """


class AgentState(TypedDict, total=False):
    question: str
    sql: str  # the model's SQL; once approved, the validator's version
    reason: str  # why the validator rejected the last SQL; empty once approved
    attempts: int  # how many times the model wrote SQL
    cost: float  # Postgres's EXPLAIN estimate for the approved SQL: work, not time (ADR 0011)
    columns: list[str]
    rows: list[tuple[Any, ...]]
    answer: str
    error: str  # set when the graph stops early; then there is no answer


def build_graph(
    model: ChatModel, layer: SemanticLayer, run: RunQuery = run_query, estimate: EstimateCost = estimate_cost
) -> CompiledStateGraph:
    """Build the graph. The nodes are closures, so they share the model, the layer, run and estimate."""
    sql_instructions = SQL_INSTRUCTIONS + "\n\n" + render_for_model(layer)

    def write_sql(state: AgentState) -> AgentState:
        messages: list[BaseMessage] = [SystemMessage(sql_instructions), HumanMessage(state["question"])]
        if state.get("reason"):
            # A retry: the model sees its rejected SQL and the validator's reason.
            messages += [
                AIMessage(state["sql"]),
                HumanMessage(f"That query was rejected: {state['reason']} Write a corrected query."),
            ]
        reply = model.invoke(messages)
        return {"sql": _sql_from(reply.text), "attempts": state.get("attempts", 0) + 1}

    def validate(state: AgentState) -> AgentState:
        checked = validate_sql(state["sql"], layer)
        if checked.approved:
            return {"sql": checked.sql, "reason": ""}
        if state["attempts"] >= MAX_ATTEMPTS:
            return {"reason": checked.reason, "error": REJECTED_TWICE}
        return {"reason": checked.reason}

    def estimate_sql(state: AgentState) -> AgentState:
        try:
            return {"cost": estimate(state["sql"], layer)}
        except (psycopg.Error, QueryRejected) as error:
            # For example a type error the validator cannot see: Postgres fails to plan it.
            logger.warning("The query could not be planned: %s", error)
            return {"error": QUERY_FAILED}

    def approval(state: AgentState) -> AgentState:
        # The graph stops here and the caller gets this value. On resume this node
        # runs again from the top and interrupt() returns the human's answer, so
        # nothing expensive goes before it: EXPLAIN already ran in estimate.
        decision = interrupt({"sql": state["sql"], "cost": state["cost"]})
        # Only an explicit True approves: "no", "false" or any other value does not.
        return {} if decision is True else {"error": QUERY_NOT_APPROVED}

    def run_sql(state: AgentState) -> AgentState:
        try:
            result = run(state["sql"], layer)
        except psycopg.errors.QueryCanceled:
            logger.warning("The query timed out: %s", state["sql"])
            return {"error": QUERY_TIMED_OUT}
        except (psycopg.Error, QueryRejected) as error:
            # The details stay in the server log: the model never sees them.
            logger.warning("The query failed: %s", error)
            return {"error": QUERY_FAILED}
        return {"columns": result.columns, "rows": result.rows}

    def answer(state: AgentState) -> AgentState:
        reply = model.invoke([SystemMessage(ANSWER_INSTRUCTIONS), HumanMessage(_answer_prompt(state))])
        return {"answer": reply.text}

    def after_validate(state: AgentState) -> str:
        if state.get("error"):
            return END
        if state["reason"]:
            return "write_sql"
        return "estimate"

    def after_estimate(state: AgentState) -> str:
        if state.get("error"):
            return END
        return "approval" if state["cost"] > EXPENSIVE_QUERY_COST else "run"

    def after_approval(state: AgentState) -> str:
        return END if state.get("error") else "run"

    def after_run(state: AgentState) -> str:
        return END if state.get("error") else "answer"

    graph = StateGraph(AgentState)
    graph.add_node("write_sql", write_sql)
    graph.add_node("validate", validate)
    graph.add_node("estimate", estimate_sql)
    graph.add_node("approval", approval)
    graph.add_node("run", run_sql)
    graph.add_node("answer", answer)
    graph.add_edge(START, "write_sql")
    graph.add_edge("write_sql", "validate")
    graph.add_conditional_edges("validate", after_validate, ["write_sql", "estimate", END])
    graph.add_conditional_edges("estimate", after_estimate, ["approval", "run", END])
    graph.add_conditional_edges("approval", after_approval, ["run", END])
    graph.add_conditional_edges("run", after_run, ["answer", END])
    graph.add_edge("answer", END)
    # The checkpointer saves the state after every step, so a paused question can resume.
    return graph.compile(checkpointer=InMemorySaver())


def ask_question(
    graph: CompiledStateGraph, question: str, *, callbacks: Callbacks = None
) -> tuple[str, dict[str, Any]]:
    """Ask one question on a new thread_id; return the id and the final state.

    If the query is expensive, the state has "__interrupt__" with the SQL and its
    cost: pass the id and the human's answer to resume_question.
    """
    thread_id = str(uuid4())
    try:
        return thread_id, graph.invoke({"question": question}, _thread_config(thread_id, callbacks))
    except Exception:
        # The caller never gets this thread_id, so nobody else could delete what the
        # question left in the checkpointer, and nobody can resume it (issue #30).
        graph.checkpointer.delete_thread(thread_id)
        raise


def resume_question(
    graph: CompiledStateGraph, thread_id: str, approved: bool, *, callbacks: Callbacks = None
) -> dict[str, Any]:
    """Continue a paused question with the human's answer: True runs the query, anything else does not.

    Raises NoPausedQuestion when the thread has no question waiting for approval.
    """
    config = _thread_config(thread_id, callbacks)
    # Check and claim under one lock: otherwise two approvals both see the pause and both run the query.
    # The lock covers only the check, not the query, so approvals of other questions do not wait for it.
    with _resuming_lock:
        # An unknown id, one whose question already finished (a restart forgot the pause), or one being resumed.
        if thread_id in _resuming or graph.get_state(config).next != ("approval",):
            raise NoPausedQuestion(f"There is no paused question for thread_id {thread_id}.")
        _resuming.add(thread_id)
    try:
        return graph.invoke(Command(resume=approved), config)
    finally:
        with _resuming_lock:
            _resuming.discard(thread_id)


def _thread_config(thread_id: str, callbacks: Callbacks) -> RunnableConfig:
    return {"callbacks": callbacks, "configurable": {"thread_id": thread_id}}


def _sql_from(reply: str) -> str:
    """The SQL in the model's reply: inside a markdown block if there is one."""
    block = CODE_BLOCK.search(reply)
    return (block.group(1) if block else reply).strip()


def _answer_prompt(state: AgentState) -> str:
    """The question, the SQL and the first rows as a plain table.

    The rows hold no personal data: the validator rejects personal columns.
    """
    rows = state["rows"]
    shown = rows[:MAX_ROWS_FOR_ANSWER]
    table = [" | ".join(state["columns"])]
    table += [" | ".join(str(value) for value in row) for row in shown]
    return "\n".join(
        [
            f"Question: {state['question']}",
            "",
            "SQL:",
            state["sql"],
            "",
            f"Result: {len(shown)} of {len(rows)} rows",
            *table,
        ]
    )
