"""Ask the agent one question with the real models: the manual smoke test of issue #17.

From backend/, with the keys in .env:

    uv run --env-file ../.env python -m data_copilot.agent "How much did we sell in October 2017?"
    uv run --env-file ../.env python -m data_copilot.agent --groq-down "How much did we sell in October 2017?"

`--groq-down` points Groq at a closed local port, so the call fails at once and
Gemini answers through the real fallback path: the only way to check Gemini's
key, model and endpoint before Groq really fails. It needs no Groq key: the
request never leaves the machine.

`--env-file` also exports the LANGSMITH_* variables, so the run shows up in
LangSmith. It spends free-tier quota, so CI never runs it.
"""

import argparse
import logging

from langchain_core.callbacks import UsageMetadataCallbackHandler
from pydantic import SecretStr

from data_copilot.agent.graph import build_graph
from data_copilot.agent.llm import build_llm
from data_copilot.config import get_settings
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer

DEFAULT_QUESTION = "How much did we sell in October 2017?"
ROWS_SHOWN = 10
CLOSED_PORT = "http://127.0.0.1:9/v1"  # nothing listens there: the connection is refused at once


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m data_copilot.agent", description=__doc__.splitlines()[0])
    parser.add_argument("question", nargs="*", help=f'default: "{DEFAULT_QUESTION}"')
    parser.add_argument("--groq-down", action="store_true", help="make Groq fail, so Gemini answers")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    question = " ".join(args.question) or DEFAULT_QUESTION
    settings = get_settings()
    if args.groq_down:
        settings = settings.model_copy(update={"groq_base_url": CLOSED_PORT, "groq_api_key": SecretStr("unused")})
    graph = build_graph(build_llm(settings), load_semantic_layer(SEMANTIC_LAYER_PATH))
    usage = UsageMetadataCallbackHandler()
    result = graph.invoke({"question": question}, config={"callbacks": [usage]})

    print(f"Question: {question}\n")
    print(f"SQL:\n{result.get('sql', '')}\n")
    if result.get("error"):
        print(f"Error: {result['error']}\n")
    else:
        rows = result["rows"]
        print(" | ".join(result["columns"]))
        for row in rows[:ROWS_SHOWN]:
            print(" | ".join(str(value) for value in row))
        print(f"({len(rows)} rows)\n")
        print(f"Answer: {result['answer']}\n")
    # The model that answered each call, and what it cost against the tokens-per-minute limit.
    print("Tokens by model:")
    for model, tokens in usage.usage_metadata.items():
        reasoning = tokens.get("output_token_details", {}).get("reasoning")
        detail = f" ({reasoning} reasoning)" if reasoning else ""
        print(f"  {model}: {tokens['input_tokens']} in, {tokens['output_tokens']} out{detail}")


if __name__ == "__main__":
    main()
