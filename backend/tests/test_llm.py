"""The web app's model: Groq first, one retry, then Gemini (issue #17).

Written before the code. ADR 0008 sets the rules: a 20-second timeout and one
retry, only on a rate limit (429), a server error (5xx) or a timeout, then
Gemini with the same rule. ADR 0009 sets the client: one ChatOpenAI per provider
with the SDK's own retries off, so ours is the only retry layer.

The tests never call a provider. A fake HTTP transport stands in for both APIs,
like Laravel's Http::fake(): each host answers with its next scripted outcome,
and every request is recorded. Counting real HTTP requests is what catches
stacked retries: if the SDK retried on its own, Groq would get more requests
than a test expects.
"""

import json
import time
from typing import Any
from uuid import UUID, uuid4

import httpx2
import openai
import pytest
from langchain_core.callbacks import BaseCallbackHandler
from pydantic import SecretStr

from data_copilot.agent.graph import build_graph
from data_copilot.agent.llm import build_llm
from data_copilot.config import get_settings
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer

GROQ = "api.groq.com"
GEMINI = "generativelanguage.googleapis.com"

# Test keys only: the real ones in .env never reach these tests.
SETTINGS = get_settings().model_copy(
    update={"groq_api_key": SecretStr("test-groq-key"), "gemini_api_key": SecretStr("test-gemini-key")}
)

QUESTION = "How many orders do we have?"


class Timeout:
    """A scripted outcome: the provider does not answer in time."""


TIMEOUT = Timeout()

# A reply text, an HTTP error status, or TIMEOUT.
Outcome = str | int | Timeout


class FakeProviders:
    """Fake Groq and Gemini APIs: each host answers with its next scripted outcome."""

    def __init__(self, groq: list[Outcome], gemini: list[Outcome] | None = None) -> None:
        self.script = {GROQ: list(groq), GEMINI: list(gemini or [])}
        self.requests: list[httpx2.Request] = []

    @property
    def hosts(self) -> list[str]:
        """The host of every request, in order."""
        return [request.url.host for request in self.requests]

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._answer))

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        script = self.script[request.url.host]
        if not script:
            # The SDK reports this as a connection error; the test then fails on `hosts`.
            raise AssertionError(f"{request.url.host} got more requests than the test expected")
        outcome = script.pop(0)
        if isinstance(outcome, Timeout):
            raise httpx2.ReadTimeout("no answer in time", request=request)
        if isinstance(outcome, int):
            return httpx2.Response(outcome, json={"error": {"message": f"scripted {outcome}"}})
        return httpx2.Response(200, json=_completion(outcome))


class TraceRecorder(BaseCallbackHandler):
    """Stands in for the LangSmith tracer: records the metadata of each model call."""

    def __init__(self) -> None:
        self.started: dict[UUID, dict[str, Any]] = {}
        self.answered: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []

    def on_chat_model_start(self, serialized: Any, messages: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self.started[run_id] = kwargs.get("metadata") or {}

    def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self.answered.append(self.started[run_id])

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self.failed.append(self.started[run_id])


def ask(fake: FakeProviders, retry_wait_s: float = 0) -> str:
    """Send QUESTION through the model client on the fake providers; return the reply text."""
    llm = build_llm(SETTINGS, http_client=fake.client(), retry_wait_s=retry_wait_s)
    return llm.invoke(QUESTION).text


def _completion(text: str) -> dict[str, Any]:
    """The smallest chat completion body the OpenAI SDK accepts."""
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "served-model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
    }


# --- Groq answers --------------------------------------------------------------


def test_a_first_success_never_calls_gemini() -> None:
    fake = FakeProviders(groq=["SELECT 1"])
    assert ask(fake) == "SELECT 1"
    assert fake.hosts == [GROQ]


def test_each_provider_gets_its_own_key_and_model_and_a_20_second_timeout() -> None:
    fake = FakeProviders(groq=[500, 500], gemini=["SELECT 1"])
    ask(fake)
    groq, _, gemini = fake.requests

    assert groq.headers["authorization"] == "Bearer test-groq-key"
    assert json.loads(groq.content)["model"] == SETTINGS.groq_model
    assert gemini.headers["authorization"] == "Bearer test-gemini-key"
    assert json.loads(gemini.content)["model"] == SETTINGS.gemini_model
    for request in fake.requests:
        assert request.extensions["timeout"]["read"] == 20


# --- One retry on Groq ---------------------------------------------------------


@pytest.mark.parametrize(
    "error", [429, 500, 503, TIMEOUT], ids=["rate-limit", "server-error", "unavailable", "timeout"]
)
def test_a_transient_error_is_retried_once_on_groq(error: Outcome) -> None:
    fake = FakeProviders(groq=[error, "SELECT 1"])
    assert ask(fake) == "SELECT 1"
    assert fake.hosts == [GROQ, GROQ]


def test_the_retry_waits_before_trying_again() -> None:
    fake = FakeProviders(groq=[429, "SELECT 1"])
    start = time.monotonic()
    ask(fake, retry_wait_s=0.2)
    assert time.monotonic() - start >= 0.2


# --- Fallback to Gemini --------------------------------------------------------


def test_a_second_transient_error_goes_to_gemini() -> None:
    # Exactly two requests to Groq: the SDK does not retry on its own (ADR 0009).
    fake = FakeProviders(groq=[429, TIMEOUT], gemini=["SELECT 1"])
    assert ask(fake) == "SELECT 1"
    assert fake.hosts == [GROQ, GROQ, GEMINI]


@pytest.mark.parametrize("error", [400, 401], ids=["bad-request", "bad-key"])
def test_a_request_error_is_not_retried_and_goes_straight_to_gemini(error: int) -> None:
    fake = FakeProviders(groq=[error], gemini=["SELECT 1"])
    assert ask(fake) == "SELECT 1"
    assert fake.hosts == [GROQ, GEMINI]


def test_a_transient_error_is_retried_once_on_gemini() -> None:
    # Gemini's free tier answers 503 "high demand" often; one retry usually gets through.
    fake = FakeProviders(groq=[429, 429], gemini=[503, "SELECT 1"])
    assert ask(fake) == "SELECT 1"
    assert fake.hosts == [GROQ, GROQ, GEMINI, GEMINI]


def test_a_request_error_is_not_retried_on_gemini() -> None:
    fake = FakeProviders(groq=[429, 429], gemini=[400])
    with pytest.raises(openai.APIError):
        ask(fake)
    assert fake.hosts == [GROQ, GROQ, GEMINI]


def test_when_gemini_fails_twice_the_error_reaches_the_caller() -> None:
    # Exactly two requests to each provider: four in all, never more.
    fake = FakeProviders(groq=[429, 429], gemini=[503, 503])
    with pytest.raises(openai.APIError):
        ask(fake)
    assert fake.hosts == [GROQ, GROQ, GEMINI, GEMINI]


def test_a_fallback_logs_why_groq_failed(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeProviders(groq=[429, 429], gemini=["SELECT 1"])
    ask(fake)
    assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
        ("WARNING", "Groq failed: OpenAIRateLimitError('Error code: 429 - scripted 429')")
    ]


def test_when_both_fail_the_gemini_error_is_logged_too(caplog: pytest.LogCaptureFixture) -> None:
    # The caller gets Groq's error, so a bad Gemini key would hide without this log.
    fake = FakeProviders(groq=[429, 429], gemini=[401])
    with pytest.raises(openai.RateLimitError):
        ask(fake)
    errors = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    assert errors == ["Gemini failed too: OpenAIAuthenticationError('Error code: 401 - scripted 401')"]


# --- Tracing --------------------------------------------------------------------


def test_the_trace_records_the_provider_and_model_of_each_call() -> None:
    fake = FakeProviders(groq=[429, 429], gemini=["SELECT 1"])
    tracer = TraceRecorder()
    llm = build_llm(SETTINGS, http_client=fake.client(), retry_wait_s=0)
    llm.invoke(QUESTION, config={"callbacks": [tracer]})

    def provider_and_model(calls: list[dict[str, Any]]) -> list[tuple[str, str]]:
        return [(call["ls_provider"], call["ls_model_name"]) for call in calls]

    assert provider_and_model(tracer.failed) == [("groq", SETTINGS.groq_model)] * 2
    assert provider_and_model(tracer.answered) == [("gemini", SETTINGS.gemini_model)]


# --- Settings -------------------------------------------------------------------


@pytest.mark.parametrize("key", ["groq_api_key", "gemini_api_key"])
def test_a_missing_api_key_stops_with_a_clear_error(key: str) -> None:
    settings = SETTINGS.model_copy(update={key: None})
    with pytest.raises(ValueError, match=key.upper()):
        build_llm(settings)


# --- The graph on the real client -----------------------------------------------


@pytest.mark.usefixtures("olist_data")
def test_the_graph_runs_on_the_model_client() -> None:
    fake = FakeProviders(groq=["SELECT COUNT(order_id) AS orders FROM orders", "We have 99,441 orders."])
    llm = build_llm(SETTINGS, http_client=fake.client(), retry_wait_s=0)
    graph = build_graph(llm, load_semantic_layer(SEMANTIC_LAYER_PATH))

    # The graph has a checkpointer (ADR 0011), so every run needs its own thread_id.
    result = graph.invoke({"question": QUESTION}, config={"configurable": {"thread_id": str(uuid4())}})

    assert result["answer"] == "We have 99,441 orders."
    assert fake.hosts == [GROQ, GROQ]
