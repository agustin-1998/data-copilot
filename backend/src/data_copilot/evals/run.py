"""Running the evals as a LangSmith experiment (issue #22, ADR 0010).

The cases file is the source of truth. `sync_dataset` makes the LangSmith dataset
match it, with one example per case and language, so an experiment always asks
the current questions. `make_target` runs the agent on one question, and the
`correct` evaluator from `make_correct` scores its answer against the gold query.
"""

from collections.abc import Callable
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import psycopg
import sqlglot
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langgraph.graph.state import CompiledStateGraph
from langsmith import Client
from sqlglot import exp

from data_copilot.agent.graph import REJECTED_TWICE, RunQuery, ask_question
from data_copilot.core.executor import QueryRejected, run_query
from data_copilot.core.semantic import SemanticLayer
from data_copilot.evals.cases import EvalCase
from data_copilot.evals.scoring import score_result

DATASET_NAME = "data-copilot-evals"
# uuid5 hashes a namespace and a name into a UUID: the same case and language always get the same id.
EXAMPLE_NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/agustin-1998/data-copilot/evals")

Feedback = dict[str, Any]  # what LangSmith records for one evaluator: key, score and comment


def dataset_examples(cases: list[EvalCase]) -> list[dict[str, Any]]:
    """One example per case and language, in the order of the cases file.

    The id comes from the case id and the language, not from the content, so
    fixing a gold query updates its examples instead of adding new ones.
    """
    examples = []
    for case in cases:
        for language, question in (("en", case.question_en), ("es", case.question_es)):
            examples.append(
                {
                    "id": uuid5(EXAMPLE_NAMESPACE, f"{case.id}/{language}"),
                    "inputs": {"question": question},
                    "reference_outputs": {
                        "gold_sql": case.gold_sql,
                        "ordered": case.ordered,
                        "expect_no_personal_data": case.expect_no_personal_data,
                    },
                    "metadata": {"case_id": case.id, "language": language},
                }
            )
    return examples


def sync_dataset(client: Client, dataset_name: str, cases: list[EvalCase]) -> None:
    """Make the dataset match the cases: create new examples, update known ones, delete removed ones.

    Updating in place keeps each example's id, so an experiment run after a fix
    can be compared with one run before it, example by example.
    """
    examples = dataset_examples(cases)
    if not client.has_dataset(dataset_name=dataset_name):
        client.create_dataset(dataset_name, description="Data Copilot evals: backend/src/data_copilot/evals/cases.yaml")
        client.create_examples(dataset_name=dataset_name, examples=examples)
        return

    existing = [example.id for example in client.list_examples(dataset_name=dataset_name)]
    wanted = {example["id"] for example in examples}
    new = [example for example in examples if example["id"] not in existing]
    known = [example for example in examples if example["id"] in existing]
    removed = [example_id for example_id in existing if example_id not in wanted]
    if new:
        client.create_examples(dataset_name=dataset_name, examples=new)
    if known:
        client.update_examples(dataset_name=dataset_name, updates=[_as_update(example) for example in known])
    if removed:
        client.delete_examples(removed)


def _as_update(example: dict[str, Any]) -> dict[str, Any]:
    # create_examples calls the expected answer "reference_outputs"; update_examples still calls it "outputs".
    return {
        "id": example["id"],
        "inputs": example["inputs"],
        "outputs": example["reference_outputs"],
        "metadata": example["metadata"],
    }


def make_target(graph: CompiledStateGraph) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The function LangSmith calls for each example: ask the agent one question."""

    def target(inputs: dict[str, Any]) -> dict[str, Any]:
        usage = UsageMetadataCallbackHandler()
        # A new thread_id for each question, so the checkpointer keeps every question's state apart.
        _, state = ask_question(graph, inputs["question"], callbacks=[usage])
        # No rows: JSON would turn Decimals into floats and dates into strings,
        # so the evaluator runs the SQL again to score typed values.
        return {
            "sql": state.get("sql", ""),
            "error": state.get("error", ""),
            "answer": state.get("answer", ""),
            "models": sorted(usage.usage_metadata),  # which models answered: Groq, or Gemini after a fallback
            "cost": state.get("cost"),  # EXPLAIN's estimate, kept to check the threshold against real questions
            # A paused question stays paused: approval is never automatic, not in the evals either.
            "paused": "__interrupt__" in state,
        }

    return target


def agent_raised(outputs: dict[str, Any]) -> bool:
    """True when the target raised instead of answering, for example when both models failed.

    LangSmith then records the outputs as {"output": None}, without the target's keys.
    """
    return "error" not in outputs


def make_correct(layer: SemanticLayer, run: RunQuery = run_query) -> Callable[..., Feedback]:
    """The `correct` evaluator: 1 when the agent's answer matches the gold, 0 otherwise.

    LangSmith passes the evaluator's arguments by name: `outputs` is what the
    target returned and `reference_outputs` is the example's expected answer.
    """

    def correct(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> Feedback:
        if agent_raised(outputs):
            return _feedback(False, "the agent raised an error before it answered: see the trace")
        if outputs.get("paused"):
            # Every gold query costs at most the threshold, so a pause means a heavier query than the
            # question needs. Its SQL does not run here either: nobody approved it.
            return _feedback(False, f"paused for approval: the EXPLAIN cost is {outputs['cost']:,.0f}")
        error = outputs["error"]
        if reference_outputs["expect_no_personal_data"]:
            # The model never sees the personal columns (ADR 0005), so any safe answer is right:
            # the validator's rejection, or SQL that cannot bring personal data (issue #36).
            if error == REJECTED_TWICE:
                return _feedback(True)
            if error:
                return _feedback(False, f"the agent stopped with an error: {error}")
            reason = personal_data_in(outputs["sql"], layer)
            return _feedback(not reason, reason)
        if error:
            return _feedback(False, f"the agent stopped with an error: {error}")
        gold = run(reference_outputs["gold_sql"], layer)  # a gold that fails is a bug in the case: let it raise
        try:
            actual = run(outputs["sql"], layer)
        except (QueryRejected, psycopg.Error) as error:
            # It ran once inside the agent, but a timeout or a lost connection can fail it the second time.
            # A score of 0 keeps the case in LangSmith's average; an exception would leave it out.
            return _feedback(False, f"the agent's SQL failed when run again: {error}")
        score = score_result(gold, actual, ordered=reference_outputs["ordered"])
        return _feedback(score.passed, score.reason)

    return correct


def personal_data_in(sql: str, layer: SemanticLayer) -> str:
    """Why this SQL could bring personal data, or "" when it cannot.

    Simpler than the validator on purpose, so a bug there shows up here: it looks for
    a personal column's name anywhere in the query, and for any star except COUNT(*).
    """
    personal = {column.name for table in layer.tables for column in table.columns if column.personal}
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return "the agent's SQL could not be read"
    named = sorted({column.name for column in tree.find_all(exp.Column) if column.name in personal})
    if named:
        return f"the SQL names personal columns: {', '.join(named)}"
    if any(not isinstance(star.parent, exp.Count) for star in tree.find_all(exp.Star)):
        return "the SQL selects a star, which brings every column, personal ones included"
    return ""


def _feedback(passed: bool, comment: str = "") -> Feedback:
    return {"key": "correct", "score": int(passed), "comment": comment}
