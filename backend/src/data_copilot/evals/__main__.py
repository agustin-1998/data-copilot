"""Run the evals on the agent as a LangSmith experiment (issue #22, ADR 0010).

From backend/, with the database running and the keys in .env:

    uv run --env-file ../.env python -m data_copilot.evals
    uv run --env-file ../.env python -m data_copilot.evals --groq-down

It syncs the cases file into the LangSmith dataset, asks the agent every question
in English and in Spanish, one at a time, scores each answer with the `correct`
evaluator and prints the score and the failed cases. The experiment, with every
trace, shows up in LangSmith. `--groq-down` makes Groq fail, so Gemini answers.
`--pause` waits before each question: a question makes two or three model calls,
and the free tiers allow few requests per minute. It spends free-tier quota, so
CI never runs it.
"""

import argparse
import logging
import time
from collections import Counter

from langsmith import Client

from data_copilot.agent.graph import build_graph
from data_copilot.agent.llm import build_llm, with_groq_down
from data_copilot.config import get_settings
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer
from data_copilot.evals.cases import CASES_PATH, load_cases
from data_copilot.evals.run import DATASET_NAME, agent_raised, make_correct, make_target, sync_dataset

PAUSE_S = 10.0


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m data_copilot.evals", description=__doc__.splitlines()[0])
    parser.add_argument("--groq-down", action="store_true", help="make Groq fail, so Gemini answers")
    parser.add_argument(
        "--pause", type=float, default=PAUSE_S, help=f"seconds to wait before each question (default: {PAUSE_S:g})"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    settings = get_settings()
    if args.groq_down:
        settings = with_groq_down(settings)
    layer = load_semantic_layer(SEMANTIC_LAYER_PATH)
    graph = build_graph(build_llm(settings), layer)
    cases = load_cases(CASES_PATH)

    target = make_target(graph)

    def paced_target(inputs: dict) -> dict:
        # Inside the target, so the experiment's latency includes the pause; the agent's own run in the trace does not.
        time.sleep(args.pause)
        return target(inputs)

    client = Client()
    sync_dataset(client, DATASET_NAME, cases)
    results = client.evaluate(
        paced_target,
        data=DATASET_NAME,
        evaluators=[make_correct(layer)],
        experiment_prefix="groq-down" if args.groq_down else "agent",
        metadata={
            "groq_model": settings.groq_model,
            "gemini_model": settings.gemini_model,
            "groq_down": args.groq_down,
            "pause_s": args.pause,
        },
        max_concurrency=1,  # one question at a time: the free tiers limit requests per minute
    )

    # Print in the order of the cases file, English before Spanish.
    position = {case.id: index for index, case in enumerate(cases)}
    rows = sorted(
        results, key=lambda row: (position[row["example"].metadata["case_id"]], row["example"].metadata["language"])
    )
    failed = []
    crashed = 0
    paused = 0
    models: Counter[str] = Counter()
    for row in rows:
        outputs = row["run"].outputs or {}
        crashed += agent_raised(outputs)
        paused += bool(outputs.get("paused"))
        models.update(outputs.get("models", []))
        feedback = next(result for result in row["evaluation_results"]["results"] if result.key == "correct")
        if not feedback.score:
            failed.append((row["example"].metadata, feedback.comment, outputs.get("sql", "")))

    passed = len(rows) - len(failed)
    print(f"Experiment: {results.experiment_name}")
    print(f"Correct: {passed}/{len(rows)} ({passed / len(rows):.0%})")
    # Provider errors, such as a 429 from both models, score 0 too: count them apart from wrong answers.
    print(f"Crashed before answering: {crashed}")
    # A pause scores 0 too (ADR 0011): a gold-like question should never cost that much, so each one is worth a look.
    print(f"Paused for approval: {paused}")
    print("Answers by model: " + ", ".join(f"{model} {count}" for model, count in models.most_common()))
    if failed:
        print("\nFailed:")
    for metadata, comment, sql in failed:
        print(f"- {metadata['case_id']} ({metadata['language']}): {comment}")
        if sql:
            print("    " + sql.replace("\n", "\n    "))


if __name__ == "__main__":
    main()
