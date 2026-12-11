"""The web app's API under /v1: ask a question, then approve or reject a paused one (issue #26).

Written before the API. The API is a thin edge over the agent: it calls only
ask_question and resume_question (#24), and turns what they return, and the
errors they raise, into HTTP. So these tests check the HTTP contract (status
codes, the response shape, what a request body may carry), not the graph's
rules, which test_agent_graph.py covers.

TestClient sends real HTTP requests to the app in the same process, without a
server, like a Laravel feature test. create_app takes the function that builds
the graph, so each test passes one with a scripted model and a fake database:
the tests never call a provider, need no API keys and never touch Postgres.
Inside a `with` block, TestClient runs the app's startup (lifespan), so every
test goes through the same startup as production.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import httpx2
import openai
import pytest
from fakes import ScriptedModel
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langgraph.graph.state import CompiledStateGraph
from pydantic import SecretStr

from data_copilot.agent.graph import QUERY_NOT_APPROVED, REJECTED_TWICE, build_graph
from data_copilot.api.app import MODEL_UNAVAILABLE, create_app
from data_copilot.config import Settings, get_settings
from data_copilot.core.executor import EXPENSIVE_QUERY_COST, QueryResult
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, SemanticLayer, load_semantic_layer
from data_copilot.core.sql_validator import validate_sql

LAYER = load_semantic_layer(SEMANTIC_LAYER_PATH)

WEB_APP = "https://data-copilot.test"
SETTINGS = get_settings().model_copy(update={"web_app_origin": WEB_APP})

QUESTION = "How much did we sell in October 2017?"
SALES_SQL = """
    SELECT date_trunc('month', orders.order_purchase_timestamp)::date AS month,
           SUM(order_items.price) AS revenue
    FROM orders
    JOIN order_items ON order_items.order_id = orders.order_id
    WHERE orders.order_status = 'delivered'
      AND orders.order_purchase_timestamp >= '2017-10-01'
      AND orders.order_purchase_timestamp < '2017-11-01'
    GROUP BY 1
"""
# The SQL the graph runs and returns: the validator's version, with its LIMIT.
VALIDATED_SQL = validate_sql(SALES_SQL, LAYER).sql
ANSWER = "We sold 648,247.65 in October 2017."

# What the fake database returns: a date and a Decimal, the types psycopg gives us.
RESULT = QueryResult(columns=["month", "revenue"], rows=[(date(2017, 10, 1), Decimal("648247.65"))])
# The same row in JSON: the date as an ISO 8601 string, the Decimal as a number.
RESULT_ROWS = [["2017-10-01", 648247.65]]

CHEAP = 0.0
EXPENSIVE = EXPENSIVE_QUERY_COST + 1

# Every reply has these fields, whatever the status.
FIELDS = {"thread_id", "status", "sql", "cost", "columns", "rows", "answer", "error"}


class FakeDatabase:
    """Stands in for estimate_cost and run_query: a fixed cost, a fixed result, and every SQL it ran."""

    def __init__(self, cost: float) -> None:
        self.cost = cost
        self.runs: list[str] = []

    def estimate(self, sql: str, layer: SemanticLayer) -> float:
        return self.cost

    def run(self, sql: str, layer: SemanticLayer) -> QueryResult:
        self.runs.append(sql)
        return RESULT


class DownModel(BaseChatModel):
    """Fails the way build_llm() fails when Groq and Gemini are both down: with a provider error."""

    @property
    def _llm_type(self) -> str:
        return "down"

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        request = httpx2.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        raise openai.APIConnectionError(message="scripted provider detail", request=request)


@contextmanager
def api(
    replies: Sequence[str] = (), cost: float = CHEAP, model: BaseChatModel | None = None
) -> Iterator[tuple[TestClient, FakeDatabase]]:
    """A client for an app whose graph has a scripted model and a fake database.

    It yields the database too, so a test can check which SQL ran.
    """
    database = FakeDatabase(cost)
    graph = build_graph(
        model or ScriptedModel(replies=list(replies)), LAYER, run=database.run, estimate=database.estimate
    )
    with TestClient(create_app(SETTINGS, build=lambda settings: graph)) as client:
        yield client, database


def ask(client: TestClient, question: str = QUESTION) -> dict[str, Any]:
    response = client.post("/v1/questions", json={"question": question})
    assert response.status_code == 200
    return response.json()


def approval(client: TestClient, thread_id: str, body: dict[str, Any]) -> httpx2.Response:
    return client.post(f"/v1/questions/{thread_id}/approval", json=body)


# --- Ask -------------------------------------------------------------------------


def test_a_cheap_question_is_answered() -> None:
    with api([SALES_SQL, ANSWER]) as (client, database):
        response = client.post("/v1/questions", json={"question": QUESTION})

    assert response.status_code == 200
    body = response.json()
    UUID(body["thread_id"])  # a new id from ask_question
    assert body == {
        "thread_id": body["thread_id"],
        "status": "answered",
        "sql": VALIDATED_SQL,
        "cost": CHEAP,
        "columns": ["month", "revenue"],
        "rows": RESULT_ROWS,
        "answer": ANSWER,
        "error": None,
    }
    assert database.runs == [VALIDATED_SQL]


def test_an_expensive_question_waits_for_approval() -> None:
    with api([SALES_SQL], cost=EXPENSIVE) as (client, database):
        body = ask(client)

    assert body == {
        "thread_id": body["thread_id"],
        "status": "needs_approval",
        # What the human approves: the SQL that would run and its EXPLAIN cost.
        "sql": VALIDATED_SQL,
        "cost": EXPENSIVE,
        "columns": [],
        "rows": [],
        "answer": None,
        "error": None,
    }
    assert database.runs == []


def test_a_question_the_validator_rejects_twice_stops_with_200() -> None:
    # The request was fine and the agent's outcome is data: not a 4xx, not a 5xx.
    with api(["DELETE FROM orders", "DELETE FROM orders"]) as (client, database):
        body = ask(client)

    assert set(body) == FIELDS
    assert body["status"] == "stopped"
    assert body["error"] == REJECTED_TWICE
    assert body["answer"] is None
    assert body["rows"] == []
    assert database.runs == []


def test_each_question_gets_a_new_thread_id_even_if_the_body_sends_one() -> None:
    with api([SALES_SQL, SALES_SQL, ANSWER], cost=EXPENSIVE) as (client, _):
        first = ask(client)
        response = client.post("/v1/questions", json={"question": QUESTION, "thread_id": first["thread_id"]})
        # The second question did not touch the first one: its pause still works.
        resumed = approval(client, first["thread_id"], {"approved": True})

    assert response.status_code == 200
    assert response.json()["thread_id"] != first["thread_id"]
    assert resumed.json()["status"] == "answered"


@pytest.mark.parametrize(
    "body",
    [{"question": ""}, {"question": "   "}, {"question": "x" * 501}, {"question": 42}, {}],
    ids=["empty", "blank", "too_long", "not_text", "missing"],
)
def test_a_question_needs_1_to_500_characters(body: dict[str, Any]) -> None:
    model = ScriptedModel(replies=[])
    with api(model=model) as (client, _):
        response = client.post("/v1/questions", json=body)

    assert response.status_code == 422
    assert model.prompts == []  # the model never saw it


def test_a_500_character_question_is_accepted() -> None:
    with api([SALES_SQL, ANSWER]) as (client, _):
        response = client.post("/v1/questions", json={"question": "x" * 500})

    assert response.status_code == 200


# --- Approve or reject -----------------------------------------------------------


def test_approving_runs_the_paused_sql_and_answers() -> None:
    with api([SALES_SQL, ANSWER], cost=EXPENSIVE) as (client, database):
        paused = ask(client)
        response = approval(client, paused["thread_id"], {"approved": True})

    assert response.status_code == 200
    assert response.json() == {
        "thread_id": paused["thread_id"],
        "status": "answered",
        "sql": VALIDATED_SQL,
        "cost": EXPENSIVE,
        "columns": ["month", "revenue"],
        "rows": RESULT_ROWS,
        "answer": ANSWER,
        "error": None,
    }
    assert database.runs == [VALIDATED_SQL]


def test_an_approval_runs_the_sql_from_the_pause_whatever_the_body_carries() -> None:
    # Only "approved" counts: the API hands resume_question a bool, never SQL or a question.
    with api([SALES_SQL, ANSWER], cost=EXPENSIVE) as (client, database):
        paused = ask(client)
        response = approval(
            client,
            paused["thread_id"],
            {"approved": True, "sql": "SELECT customer_unique_id FROM customers", "question": "Who buys?"},
        )

    assert response.status_code == 200
    assert response.json()["sql"] == VALIDATED_SQL
    assert database.runs == [VALIDATED_SQL]


def test_rejecting_stops_the_question_without_running_it() -> None:
    with api([SALES_SQL], cost=EXPENSIVE) as (client, database):
        paused = ask(client)
        response = approval(client, paused["thread_id"], {"approved": False})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "stopped"
    assert body["error"] == QUERY_NOT_APPROVED
    assert body["answer"] is None
    assert database.runs == []


@pytest.mark.parametrize(
    "body",
    [{"approved": "yes"}, {"approved": "true"}, {"approved": 1}, {"approved": None}, {}],
    ids=["yes", "true_as_text", "one", "null", "missing"],
)
def test_approved_must_be_a_json_boolean(body: dict[str, Any]) -> None:
    with api([SALES_SQL, ANSWER], cost=EXPENSIVE) as (client, database):
        paused = ask(client)
        response = approval(client, paused["thread_id"], body)
        runs_after_422 = list(database.runs)
        # Nothing changed: the question is still paused, so a real yes still works.
        retry = approval(client, paused["thread_id"], {"approved": True})

    assert response.status_code == 422
    assert runs_after_422 == []
    assert retry.json()["status"] == "answered"


def test_an_unknown_thread_id_gets_404() -> None:
    with api() as (client, _):
        response = approval(client, str(uuid4()), {"approved": True})

    assert response.status_code == 404
    assert "no paused question" in response.json()["detail"].lower()


def test_a_question_that_never_paused_gets_404() -> None:
    with api([SALES_SQL, ANSWER]) as (client, database):
        answered = ask(client)
        response = approval(client, answered["thread_id"], {"approved": True})

    assert response.status_code == 404
    assert database.runs == [VALIDATED_SQL]  # once, when it was asked


def test_a_second_approval_gets_404() -> None:
    with api([SALES_SQL, ANSWER], cost=EXPENSIVE) as (client, database):
        paused = ask(client)
        first = approval(client, paused["thread_id"], {"approved": True})
        second = approval(client, paused["thread_id"], {"approved": True})

    assert first.status_code == 200
    assert second.status_code == 404
    assert database.runs == [VALIDATED_SQL]  # once, not twice


# --- Failures and the app around the routes ----------------------------------------


def test_when_both_providers_fail_the_api_answers_503(caplog: pytest.LogCaptureFixture) -> None:
    with api(model=DownModel()) as (client, _):
        response = client.post("/v1/questions", json={"question": QUESTION})

    assert response.status_code == 503
    assert response.json() == {"detail": MODEL_UNAVAILABLE}
    # The provider's error stays in the server log; the client gets only "try again later".
    assert "scripted provider detail" not in response.text
    assert "scripted provider detail" in caplog.text


def test_health_answers_200_without_calling_the_model() -> None:
    model = ScriptedModel(replies=[])
    with api(model=model) as (client, _):
        response = client.get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert model.prompts == []


def test_the_graph_is_built_once_at_startup_and_shared() -> None:
    database = FakeDatabase(EXPENSIVE)
    builds: list[Settings] = []

    def build(settings: Settings) -> CompiledStateGraph:
        builds.append(settings)
        model = ScriptedModel(replies=[SALES_SQL, ANSWER])
        return build_graph(model, LAYER, run=database.run, estimate=database.estimate)

    with TestClient(create_app(SETTINGS, build=build)) as client:
        assert len(builds) == 1  # at startup, before any request
        paused = ask(client)
        response = approval(client, paused["thread_id"], {"approved": True})

    # Both requests used the startup graph, so the approval found the pause in its checkpointer.
    assert response.json()["status"] == "answered"
    assert builds == [SETTINGS]


def test_the_production_startup_builds_the_agent_graph() -> None:
    # The other tests pass their own build; this one runs the default, build_web_graph, as uvicorn does.
    # Fake keys are enough: building the model clients calls no provider, and health never reaches the model.
    settings = SETTINGS.model_copy(
        update={"groq_api_key": SecretStr("test-groq-key"), "gemini_api_key": SecretStr("test-gemini-key")}
    )
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/v1/health")

    assert response.status_code == 200
    assert isinstance(app.state.graph, CompiledStateGraph)
    assert "approval" in app.state.graph.nodes


def test_without_a_groq_key_the_api_does_not_start() -> None:
    # Fail fast: no server is better than one that answers every question with 503.
    settings = SETTINGS.model_copy(update={"groq_api_key": None, "gemini_api_key": SecretStr("test-gemini-key")})
    with pytest.raises(ValueError, match="GROQ_API_KEY"), TestClient(create_app(settings)):
        pass


@pytest.mark.parametrize(("origin", "allowed"), [(WEB_APP, True), ("https://another-site.test", False)])
def test_cors_lets_only_the_web_app_call_the_api(origin: str, allowed: bool) -> None:
    # The browser's preflight: before a cross-origin POST with JSON, it asks the API whether this origin may call it.
    with api() as (client, _):
        response = client.options(
            "/v1/questions",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

    assert response.headers.get("access-control-allow-origin") == (origin if allowed else None)
