"""Guards for the public API (issue #30, ADR 0012).

Written before the implementation. On the internet anyone can call the API, so it
needs three guards that the laptop demo did not:

- Daily limits: each visitor (client IP) may ask a few questions per UTC day, and
  the whole demo a few more, so one visitor cannot spend the day's free model
  quota. Only new questions count; approvals belong to a question already counted.
- A deadline: a question or an approval that takes too long gets 504, instead of
  holding the request open.
- Memory: a pause expires, and a finished question leaves the checkpointer, so
  InMemorySaver stops growing with every question.

The visitor is the client IP. In production every request reaches the API through
Caddy, so the API reads the visitor from X-Forwarded-For, but only when the request
comes from Caddy: anyone else could write any IP in that header.

The tests use small limits (2 per visitor, 3 a day) and short times so they run
fast; one test checks the production values.
"""

import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from typing import Any, cast

import httpx2
import pytest
from fakes import ScriptedModel
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ValidationError
from test_api import ANSWER, CHEAP, EXPENSIVE, LAYER, QUESTION, SALES_SQL, SETTINGS, DownModel, FakeDatabase

from data_copilot.agent.graph import build_graph
from data_copilot.api.app import TOOK_TOO_LONG, create_app
from data_copilot.api.limits import DAILY_LIMIT_REACHED, VISITOR_LIMIT_REACHED, DailyLimits, LimitReached
from data_copilot.config import Settings
from data_copilot.core.executor import QueryResult
from data_copilot.core.semantic import SemanticLayer

# Where Caddy's requests come from, on the Compose network (any fixed address works here).
PROXY = "172.18.0.2"
# A machine that reaches the API directly, without going through Caddy.
STRANGER = "198.51.100.7"
# Visitors, as Caddy writes them in X-Forwarded-For (documentation addresses).
VISITOR_A = "203.0.113.10"
VISITOR_B = "203.0.113.20"
VISITOR_C = "203.0.113.30"

SMALL_LIMITS = {"questions_per_visitor_per_day": 2, "questions_per_day": 3, "trusted_proxies": PROXY}


@contextmanager
def api(
    replies: Sequence[str] = (),
    *,
    cost: float = EXPENSIVE,
    model: BaseChatModel | None = None,
    database: FakeDatabase | None = None,
    peer: str = PROXY,
    **settings: Any,
) -> Iterator[TestClient]:
    """A client for an app with a scripted model, a fake database and SMALL_LIMITS.

    The cost defaults to EXPENSIVE, so each question pauses after one model reply.
    `peer` is the address every request comes from: Caddy unless a test says otherwise.
    Keyword arguments override settings, e.g. question_deadline_seconds=0.2.
    """
    database = database or FakeDatabase(cost)
    graph = build_graph(
        model or ScriptedModel(replies=list(replies)), LAYER, run=database.run, estimate=database.estimate
    )
    app = create_app(SETTINGS.model_copy(update={**SMALL_LIMITS, **settings}), build=lambda _: graph)
    with TestClient(app, client=(peer, 50000)) as client:
        yield client


def ask_as(client: TestClient, visitor: str, question: str = QUESTION) -> httpx2.Response:
    """Ask the way Caddy forwards a visitor's question: with the visitor's IP in X-Forwarded-For."""
    return client.post("/v1/questions", json={"question": question}, headers={"X-Forwarded-For": visitor})


def approve_as(client: TestClient, visitor: str, thread_id: str, approved: bool = True) -> httpx2.Response:
    return client.post(
        f"/v1/questions/{thread_id}/approval", json={"approved": approved}, headers={"X-Forwarded-For": visitor}
    )


def in_memory(client: TestClient, thread_id: str) -> bool:
    """Whether the graph's checkpointer still holds this question's state."""
    graph = cast(FastAPI, client.app).state.graph
    return graph.checkpointer.get_tuple({"configurable": {"thread_id": thread_id}}) is not None


def memory_is_empty(client: TestClient) -> bool:
    """Whether the graph's checkpointer holds no question at all."""
    graph = cast(FastAPI, client.app).state.graph
    return not list(graph.checkpointer.list(None))


def eventually(condition: Callable[[], bool], seconds: float = 2.0) -> bool:
    """Wait until the condition holds, for work that finishes in another thread."""
    give_up_at = time.monotonic() + seconds
    while time.monotonic() < give_up_at:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


# --- Daily limits ------------------------------------------------------------------


def test_a_visitor_over_the_daily_limit_gets_429() -> None:
    model = ScriptedModel(replies=[SALES_SQL] * 2)
    with api(model=model) as client:
        responses = [ask_as(client, VISITOR_A) for _ in range(3)]

    assert [response.status_code for response in responses] == [200, 200, 429]
    assert responses[2].json() == {"detail": VISITOR_LIMIT_REACHED}
    assert len(model.prompts) == 2  # the refused question never reached the model


def test_one_visitor_over_the_limit_does_not_affect_another() -> None:
    with api([SALES_SQL] * 3) as client:
        first = [ask_as(client, VISITOR_A).status_code for _ in range(3)]
        other = ask_as(client, VISITOR_B)

    assert first == [200, 200, 429]
    assert other.status_code == 200


def test_the_daily_total_counts_every_visitor() -> None:
    # 3 a day in total: A asks twice and B once, so C, a new visitor, is refused.
    with api([SALES_SQL] * 3) as client:
        allowed = [ask_as(client, visitor).status_code for visitor in (VISITOR_A, VISITOR_A, VISITOR_B)]
        late = ask_as(client, VISITOR_C)

    assert allowed == [200, 200, 200]
    assert late.status_code == 429
    assert late.json() == {"detail": DAILY_LIMIT_REACHED}


def test_a_refused_question_does_not_use_up_the_daily_total() -> None:
    # A visitor who keeps asking after their limit must not use up everyone else's questions.
    with api([SALES_SQL] * 3) as client:
        first = [ask_as(client, VISITOR_A).status_code for _ in range(5)]
        other = ask_as(client, VISITOR_B)

    assert first == [200, 200, 429, 429, 429]
    assert other.status_code == 200  # the total is 3: A's two questions and this one


def test_approvals_do_not_count_and_work_at_the_limit() -> None:
    # 2 per visitor: two questions and both approvals go through. The approval belongs to
    # a question that was already counted, so it is not refused even at the limit.
    with api([SALES_SQL, ANSWER, SALES_SQL, ANSWER]) as client:
        first = ask_as(client, VISITOR_A).json()
        first_approval = approve_as(client, VISITOR_A, first["thread_id"])
        second = ask_as(client, VISITOR_A)  # would be 429 if the approval had counted
        second_approval = approve_as(client, VISITOR_A, second.json()["thread_id"])

    assert first_approval.json()["status"] == "answered"
    assert second.status_code == 200
    assert second_approval.json()["status"] == "answered"


def test_a_question_rejected_with_422_does_not_count() -> None:
    # The model never saw it, so it cost nothing.
    with api([SALES_SQL] * 2) as client:
        invalid = [ask_as(client, VISITOR_A, question="").status_code for _ in range(3)]
        valid = [ask_as(client, VISITOR_A).status_code for _ in range(2)]

    assert invalid == [422, 422, 422]
    assert valid == [200, 200]


class FakeCalendar:
    """Today's date, set by the test."""

    def __init__(self, day: date) -> None:
        self.day = day

    def today(self) -> date:
        return self.day


def test_the_counts_start_again_on_a_new_utc_day() -> None:
    calendar = FakeCalendar(date(2026, 12, 14))
    limits = DailyLimits(per_visitor=1, per_day=2, today=calendar.today)
    limits.take(VISITOR_A)
    limits.take(VISITOR_B)
    with pytest.raises(LimitReached, match=VISITOR_LIMIT_REACHED):
        limits.take(VISITOR_A)
    with pytest.raises(LimitReached, match=DAILY_LIMIT_REACHED):
        limits.take(VISITOR_C)

    calendar.day = date(2026, 12, 15)

    limits.take(VISITOR_A)  # a new day: no LimitReached
    limits.take(VISITOR_C)


def test_the_production_values() -> None:
    defaults = {name: field.default for name, field in Settings.model_fields.items()}

    assert defaults["questions_per_visitor_per_day"] == 10
    assert defaults["questions_per_day"] == 150
    assert defaults["question_deadline_seconds"] == 90
    assert defaults["pause_max_age_seconds"] == 15 * 60
    # Without a setting the API trusts the header only from this machine, like uvicorn's default.
    assert defaults["trusted_proxies"] == "127.0.0.1"


@pytest.mark.parametrize(
    "update",
    [
        {"questions_per_visitor_per_day": 0},
        {"questions_per_day": -1},
        {"question_deadline_seconds": 0},
        {"pause_max_age_seconds": 0},
        {"trusted_proxies": "*"},
        {"trusted_proxies": "172.18.0.2, *"},
    ],
    ids=["no_questions_per_visitor", "negative_total", "no_deadline", "no_pause_age", "any_proxy", "any_proxy_in_a_list"],
)
def test_the_settings_refuse_values_that_break_a_guard(update: dict[str, Any]) -> None:
    # "*" would trust X-Forwarded-For from anyone: every caller could pick a new IP and skip the limits.
    with pytest.raises(ValidationError):
        Settings(copilot_owner_password="test", copilot_reader_password="test", **update)


# --- Which IP is the visitor -------------------------------------------------------


def test_behind_the_trusted_proxy_each_forwarded_ip_is_a_visitor() -> None:
    with api([SALES_SQL] * 3, questions_per_visitor_per_day=1) as client:
        statuses = [ask_as(client, visitor).status_code for visitor in (VISITOR_A, VISITOR_B, VISITOR_A)]

    assert statuses == [200, 200, 429]


def test_from_any_other_address_the_forwarded_header_is_ignored() -> None:
    # Anyone can write X-Forwarded-For. A caller who skips Caddy must not get a fresh
    # limit by sending a new IP in the header each time: the API counts the socket address.
    with api([SALES_SQL] * 2, questions_per_visitor_per_day=1, peer=STRANGER) as client:
        statuses = [ask_as(client, visitor).status_code for visitor in (VISITOR_A, VISITOR_B)]

    assert statuses == [200, 429]


# --- Deadline ----------------------------------------------------------------------


class StuckModel(BaseChatModel):
    """A provider that does not reply until the test lets it go."""

    released: threading.Event

    @property
    def _llm_type(self) -> str:
        return "stuck"

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        self.released.wait(timeout=10)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=SALES_SQL))])


class StuckDatabase(FakeDatabase):
    """An approved query that runs until the test lets it go, like a slow expensive query."""

    def __init__(self, released: threading.Event) -> None:
        super().__init__(EXPENSIVE)
        self.released = released

    def run(self, sql: str, layer: SemanticLayer) -> QueryResult:
        self.released.wait(timeout=10)
        return super().run(sql, layer)


def test_a_question_over_the_deadline_gets_504() -> None:
    released = threading.Event()
    with api(model=StuckModel(released=released), question_deadline_seconds=0.2) as client:
        try:
            response = ask_as(client, VISITOR_A)
        finally:
            released.set()  # let the abandoned work finish before the app shuts down

    assert response.status_code == 504
    assert response.json() == {"detail": TOOK_TOO_LONG}


def test_an_approval_over_the_deadline_gets_504() -> None:
    released = threading.Event()
    with api([SALES_SQL, ANSWER], database=StuckDatabase(released), question_deadline_seconds=0.2) as client:
        try:
            paused = ask_as(client, VISITOR_A).json()
            response = approve_as(client, VISITOR_A, paused["thread_id"])
        finally:
            released.set()

    assert paused["status"] == "needs_approval"
    assert response.status_code == 504
    assert response.json() == {"detail": TOOK_TOO_LONG}


def test_work_abandoned_at_the_deadline_still_cleans_up() -> None:
    # The 504 ends the request, not the work. When the model finally replies, the
    # worker thread finishes the question and removes it from memory on its own.
    released = threading.Event()
    with api(model=StuckModel(released=released), cost=CHEAP, question_deadline_seconds=0.2) as client:
        try:
            response = ask_as(client, VISITOR_A)
            kept_while_running = not memory_is_empty(client)
        finally:
            released.set()
        cleaned_up = eventually(lambda: memory_is_empty(client))

    assert response.status_code == 504
    assert kept_while_running
    assert cleaned_up


# --- Memory ------------------------------------------------------------------------


def test_an_expired_pause_is_removed_and_its_approval_gets_404() -> None:
    with api([SALES_SQL] * 2, pause_max_age_seconds=0.2) as client:
        paused = ask_as(client, VISITOR_A).json()
        kept_while_fresh = in_memory(client, paused["thread_id"])
        time.sleep(0.3)
        ask_as(client, VISITOR_B)  # any new question clears the expired pauses
        kept_after_expiry = in_memory(client, paused["thread_id"])
        response = approve_as(client, VISITOR_A, paused["thread_id"])

    assert kept_while_fresh
    assert not kept_after_expiry
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("cost", "replies", "approved"),
    [
        (CHEAP, [SALES_SQL, ANSWER], None),
        (CHEAP, ["DELETE FROM orders", "DELETE FROM orders"], None),
        (EXPENSIVE, [SALES_SQL, ANSWER], True),
        (EXPENSIVE, [SALES_SQL], False),
    ],
    ids=["answered", "stopped", "approved", "rejected"],
)
def test_a_finished_question_leaves_memory(cost: float, replies: list[str], approved: bool | None) -> None:
    # Nobody can come back to a finished question, so its state goes as soon as it ends.
    with api(replies, cost=cost) as client:
        reply = ask_as(client, VISITOR_A).json()
        if approved is not None:
            reply = approve_as(client, VISITOR_A, reply["thread_id"], approved).json()
        kept = in_memory(client, reply["thread_id"])

    assert reply["status"] in ("answered", "stopped")
    assert not kept


def test_a_question_that_fails_leaves_memory() -> None:
    with api(model=DownModel()) as client:
        response = ask_as(client, VISITOR_A)
        empty = memory_is_empty(client)

    assert response.status_code == 503
    assert empty
