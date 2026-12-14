"""The web app's API under /v1: ask a question, then approve or reject a paused one (issues #26 and #30).

The API is a thin edge over the agent. It calls only ask_question and
resume_question, never graph.invoke, so the thread and approval rules of #24
hold here too. Its job is to turn their results and errors into HTTP:

    POST /v1/questions                        {"question"}  -> 200 answered | needs_approval | stopped
    POST /v1/questions/{thread_id}/approval   {"approved"}  -> 200, the same shape
    GET  /v1/health                                         -> 200, for the deployment's health check

- A stopped question is a 200: the request was fine, and the agent's outcome is data.
- An approval with no paused question behind it gets 404: for the client, that pause does not exist.
- A provider error (Groq and Gemini both failed) becomes a 503; the details stay in the log.

The API is public (ADR 0012), so it guards itself (#30):

- 429 when a visitor, or the whole demo, has used up today's questions. Only new
  questions count. The visitor is the client IP, read from X-Forwarded-For only
  when the request comes from a trusted proxy (Caddy).
- 504 when a question or an approval takes longer than the deadline.
- A pause expires after a while, and a finished question leaves the checkpointer,
  so memory does not grow with every question.

The graph is built once, at startup (lifespan), and every request shares it:
the pause lives in its checkpointer, so the approval must reach the same graph.
InMemorySaver keeps that state in this process only, and so do the limits, so
the API runs with a single worker (ADR 0012).

graph.invoke blocks while it waits for the model and Postgres, so the handlers
run the agent in a worker thread and wait for it with a deadline. The event loop
stays free for the other requests meanwhile.

From backend/, with the keys in .env (uvicorn calls create_app itself):

    uv run --env-file ../.env uvicorn data_copilot.api.app:create_app --factory
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

import anyio
import openai
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.graph.state import CompiledStateGraph
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from data_copilot.agent.graph import NoPausedQuestion, ask_question, build_graph, resume_question
from data_copilot.agent.llm import build_llm
from data_copilot.api.limits import DailyLimits, LimitReached, PausedQuestions
from data_copilot.api.schemas import AgentReply, ApprovalIn, QuestionIn
from data_copilot.config import Settings, get_settings
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer

logger = logging.getLogger(__name__)

MODEL_UNAVAILABLE = "The model is not available right now. Try again later."
NO_PAUSED_QUESTION = "There is no paused question for this thread_id."
TOOK_TOO_LONG = "The question took too long. Try again, or ask a simpler question."

GraphBuilder = Callable[[Settings], CompiledStateGraph]

router = APIRouter(prefix="/v1")


def build_web_graph(settings: Settings) -> CompiledStateGraph:
    """The production graph: Groq, then Gemini (ADR 0008), over the semantic layer."""
    return build_graph(build_llm(settings), load_semantic_layer(SEMANTIC_LAYER_PATH))


def create_app(settings: Settings | None = None, build: GraphBuilder = build_web_graph) -> FastAPI:
    """Build the app. `build` makes the graph at startup: the tests pass one with a scripted model."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Before the yield: once, when the server starts. The server then serves
        # requests until it stops; nothing needs closing after the yield.
        app.state.settings = settings
        app.state.graph = build(settings)
        app.state.limits = DailyLimits(settings.questions_per_visitor_per_day, settings.questions_per_day)
        app.state.pauses = PausedQuestions(settings.pause_max_age_seconds)
        yield

    app = FastAPI(title="Data Copilot", lifespan=lifespan)
    # Browsers let only the web app's pages call the API. CORS is not authentication:
    # curl or a server ignores it, so the daily limits are what protect the model quota.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_app_origin],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    # Added last, so it runs first: by the time a handler reads request.client, the
    # visitor's IP from X-Forwarded-For has replaced Caddy's, if Caddy sent the request.
    # The uvicorn CLI adds this same middleware on its own (trusting 127.0.0.1), so in
    # production run it with --no-proxy-headers: TRUSTED_PROXIES is the only setting.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxies)
    app.add_exception_handler(openai.APIError, _model_unavailable)
    app.include_router(router)
    return app


def get_graph(request: Request) -> CompiledStateGraph:
    """The graph built at startup: one per process, shared by every request."""
    return request.app.state.graph


def get_limits(request: Request) -> DailyLimits:
    return request.app.state.limits


def get_pauses(request: Request) -> PausedQuestions:
    return request.app.state.pauses


# A parameter typed Graph gets the startup graph, like a type-hinted service in a Laravel controller.
Graph = Annotated[CompiledStateGraph, Depends(get_graph)]
Limits = Annotated[DailyLimits, Depends(get_limits)]
Pauses = Annotated[PausedQuestions, Depends(get_pauses)]


@router.post("/questions")
async def ask(body: QuestionIn, request: Request, graph: Graph, limits: Limits, pauses: Pauses) -> AgentReply:
    # The body is valid by now (FastAPI answers 422 before the handler), so a 422 never counts.
    try:
        limits.take(_visitor(request))
    except LimitReached as reached:
        raise HTTPException(status_code=429, detail=str(reached)) from None
    _drop_expired_pauses(graph, pauses)
    return await _within_deadline(request, _ask, graph, pauses, body.question)


@router.post("/questions/{thread_id}/approval")
async def approve(thread_id: str, body: ApprovalIn, request: Request, graph: Graph, pauses: Pauses) -> AgentReply:
    # No limit here: the approval belongs to a question that was already counted.
    _drop_expired_pauses(graph, pauses)
    # Claimed before it runs: a second approval, or the sweep, no longer finds it.
    if not pauses.claim(thread_id):
        raise HTTPException(status_code=404, detail=NO_PAUSED_QUESTION)
    try:
        return await _within_deadline(request, _approve, graph, thread_id, body.approved)
    except NoPausedQuestion:
        # The agent's own check (#24) disagreed with the claim: the client still sees a missing pause.
        raise HTTPException(status_code=404, detail=NO_PAUSED_QUESTION) from None


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _visitor(request: Request) -> str:
    """The client IP. Behind Caddy, ProxyHeadersMiddleware already put the visitor's IP here."""
    return request.client.host if request.client else "unknown"


async def _within_deadline(request: Request, work: Callable[..., AgentReply], *args: Any) -> AgentReply:
    """Run blocking agent work in a worker thread; answer 504 if it takes longer than the deadline.

    Python cannot stop a thread, so on a timeout the work goes on in the background
    (abandon_on_cancel) and still does its own cleanup; only the request stops waiting.
    The model calls it makes still spend quota: the daily limits protect the quota,
    the deadline protects the request.
    """
    seconds = request.app.state.settings.question_deadline_seconds
    try:
        with anyio.fail_after(seconds):
            return await anyio.to_thread.run_sync(work, *args, abandon_on_cancel=True)
    except TimeoutError:
        raise HTTPException(status_code=504, detail=TOOK_TOO_LONG) from None


# _ask and _approve run in the worker thread, so they finish their bookkeeping even
# when the request has already got its 504.


def _ask(graph: CompiledStateGraph, pauses: PausedQuestions, question: str) -> AgentReply:
    thread_id, state = ask_question(graph, question)
    reply = AgentReply.from_state(thread_id, state)
    if reply.status == "needs_approval":
        pauses.add(thread_id)
    else:
        _forget(graph, thread_id)
    return reply


def _approve(graph: CompiledStateGraph, thread_id: str, approved: bool) -> AgentReply:
    try:
        return AgentReply.from_state(thread_id, resume_question(graph, thread_id, approved))
    finally:
        # Answered, stopped or failed: its pause is claimed, so nobody can come back to it.
        _forget(graph, thread_id)


def _drop_expired_pauses(graph: CompiledStateGraph, pauses: PausedQuestions) -> None:
    # Swept on each request instead of on a timer: while nobody asks, nothing grows.
    for thread_id in pauses.pop_expired():
        _forget(graph, thread_id)


def _forget(graph: CompiledStateGraph, thread_id: str) -> None:
    """Delete a question's state from the checkpointer."""
    graph.checkpointer.delete_thread(thread_id)


def _model_unavailable(request: Request, error: Exception) -> JSONResponse:
    # build_llm raises a provider error only after Groq and Gemini both failed.
    # The client gets "try again later"; what the provider said stays in the log.
    logger.error("The model providers failed: %s", error)
    return JSONResponse(status_code=503, content={"detail": MODEL_UNAVAILABLE})
