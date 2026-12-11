"""The web app's API under /v1: ask a question, then approve or reject a paused one (issue #26).

The API is a thin edge over the agent. It calls only ask_question and
resume_question, never graph.invoke, so the thread and approval rules of #24
hold here too. Its job is to turn their results and errors into HTTP:

    POST /v1/questions                        {"question"}  -> 200 answered | needs_approval | stopped
    POST /v1/questions/{thread_id}/approval   {"approved"}  -> 200, the same shape
    GET  /v1/health                                         -> 200, for the deployment's health check

- A stopped question is a 200: the request was fine, and the agent's outcome is data.
- NoPausedQuestion from resume_question becomes a 404: for the client, that pause does not exist.
- A provider error (Groq and Gemini both failed) becomes a 503; the details stay in the log.

The graph is built once, at startup (lifespan), and every request shares it:
the pause lives in its checkpointer, so the approval must reach the same graph.
InMemorySaver keeps that state in this process only, so the API runs with a
single worker until the checkpointer is shared (deployment issue).

The handlers are plain `def`: graph.invoke blocks while it waits for the model
and Postgres, so FastAPI runs each request in its thread pool and the event loop
stays free for the others.

From backend/, with the keys in .env (uvicorn calls create_app itself):

    uv run --env-file ../.env uvicorn data_copilot.api.app:create_app --factory
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated

import openai
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.graph.state import CompiledStateGraph

from data_copilot.agent.graph import NoPausedQuestion, ask_question, build_graph, resume_question
from data_copilot.agent.llm import build_llm
from data_copilot.api.schemas import AgentReply, ApprovalIn, QuestionIn
from data_copilot.config import Settings, get_settings
from data_copilot.core.semantic import SEMANTIC_LAYER_PATH, load_semantic_layer

logger = logging.getLogger(__name__)

MODEL_UNAVAILABLE = "The model is not available right now. Try again later."
NO_PAUSED_QUESTION = "There is no paused question for this thread_id."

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
        app.state.graph = build(settings)
        yield

    app = FastAPI(title="Data Copilot", lifespan=lifespan)
    # Browsers let only the web app's pages call the API. CORS is not authentication:
    # curl or a server ignores it, so the daily limit comes with the deployment.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_app_origin],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    app.add_exception_handler(openai.APIError, _model_unavailable)
    app.include_router(router)
    return app


def get_graph(request: Request) -> CompiledStateGraph:
    """The graph built at startup: one per process, shared by every request."""
    return request.app.state.graph


# A parameter typed Graph gets the startup graph, like a type-hinted service in a Laravel controller.
Graph = Annotated[CompiledStateGraph, Depends(get_graph)]


@router.post("/questions")
def ask(body: QuestionIn, graph: Graph) -> AgentReply:
    thread_id, state = ask_question(graph, body.question)
    return AgentReply.from_state(thread_id, state)


@router.post("/questions/{thread_id}/approval")
def approve(thread_id: str, body: ApprovalIn, graph: Graph) -> AgentReply:
    try:
        state = resume_question(graph, thread_id, body.approved)
    except NoPausedQuestion:
        # The agent says what happened; HTTP calls a missing resource a 404.
        raise HTTPException(status_code=404, detail=NO_PAUSED_QUESTION) from None
    return AgentReply.from_state(thread_id, state)


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _model_unavailable(request: Request, error: Exception) -> JSONResponse:
    # build_llm raises a provider error only after Groq and Gemini both failed.
    # The client gets "try again later"; what the provider said stays in the log.
    logger.error("The model providers failed: %s", error)
    return JSONResponse(status_code=503, content={"detail": MODEL_UNAVAILABLE})
