"""The agent graph: write SQL, validate it, run it, answer (issue #16).

Our code fixes the order of the steps, not the model: the model writes the SQL
and the answer, and the graph decides whether the SQL runs. So the validator
cannot be skipped, whatever the model writes.

    START -> write_sql -> validate -> run -> answer -> END
                 ^            |         |
                 +- rejected -+         +-- database error --> END
                   (once; a second rejection goes to END)

The model and the function that runs SQL are parameters: the web app passes
build_llm() from llm.py (Groq, then Gemini), and the tests pass a scripted model.
"""

import logging
import re
from collections.abc import Callable
from typing import Any, TypedDict

import psycopg
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from data_copilot.core.executor import QueryRejected, QueryResult, run_query
from data_copilot.core.semantic import SemanticLayer, render_for_model
from data_copilot.core.sql_validator import validate_sql

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 2  # the first SQL and one rewrite
MAX_ROWS_FOR_ANSWER = 50  # the caller gets every row; the model reads only these

# Errors for the user. They never go back to the model.
REJECTED_TWICE = "I could not write a safe query for this question. Try asking it another way."
QUERY_TIMED_OUT = "The query took too long and was cancelled. Try a narrower question."
QUERY_FAILED = "The database could not run the query."

SQL_INSTRUCTIONS = """You write one PostgreSQL SELECT query that answers the user's question.
Use only the tables, columns and metrics below. When the question asks for a metric, use its expression and filters.
Reply with the SQL only, without explanations."""

ANSWER_INSTRUCTIONS = """You answer the user's question in one or two short sentences.
Use only the query result you are given. Do not invent numbers."""

# Models often wrap SQL in a markdown block, sometimes after a sentence: ```sql ... ```
CODE_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

RunQuery = Callable[[str, SemanticLayer], QueryResult]
# Messages in, one message out: a chat model, or one wrapped in retries and fallbacks.
ChatModel = Runnable[LanguageModelInput, BaseMessage]


class AgentState(TypedDict, total=False):
    question: str
    sql: str  # the model's SQL; once approved, the validator's version
    reason: str  # why the validator rejected the last SQL; empty once approved
    attempts: int  # how many times the model wrote SQL
    columns: list[str]
    rows: list[tuple[Any, ...]]
    answer: str
    error: str  # set when the graph stops early; then there is no answer


def build_graph(model: ChatModel, layer: SemanticLayer, run: RunQuery = run_query) -> CompiledStateGraph:
    """Build the graph. The nodes are closures, so they share the model, the layer and run."""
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
        return "run"

    def after_run(state: AgentState) -> str:
        return END if state.get("error") else "answer"

    graph = StateGraph(AgentState)
    graph.add_node("write_sql", write_sql)
    graph.add_node("validate", validate)
    graph.add_node("run", run_sql)
    graph.add_node("answer", answer)
    graph.add_edge(START, "write_sql")
    graph.add_edge("write_sql", "validate")
    graph.add_conditional_edges("validate", after_validate, ["write_sql", "run", END])
    graph.add_conditional_edges("run", after_run, ["answer", END])
    graph.add_edge("answer", END)
    return graph.compile()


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
