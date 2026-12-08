"""The web app's model: Groq first, then Gemini, each with one retry (issue #17).

ADR 0008 sets the rules and ADR 0009 the client:

    Groq --429, 5xx or timeout--> wait, Groq once more --any API error--> Gemini
      |
      +--any other API error (400, 401, connection)--> Gemini

    Gemini --429, 5xx or timeout--> wait, Gemini once more --any API error--> caller

Both providers go through ChatOpenAI on their OpenAI-compatible endpoints, so a
429 is the same RateLimitError from either one, and one retry rule fits both.
The SDK's own retries are off: `.with_retry()` is the only retry layer, so
retries never stack. Gemini's free tier often answers 503 "high demand", which
is why it gets the same retry. One call waits about a minute and a half at
worst; a question makes up to three calls, so the endpoint needs its own deadline.
"""

import logging
from collections.abc import Callable

import httpx2
import openai
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import BaseMessage
from langchain_core.runnables import Runnable
from langchain_core.tracers.schemas import Run
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from data_copilot.config import Settings

logger = logging.getLogger(__name__)

CLOSED_PORT = "http://127.0.0.1:9/v1"  # nothing listens there: the connection is refused at once
TIMEOUT_S = 20
ATTEMPTS = 2  # the first call and one retry
RETRY_WAIT_S = 1.0  # the wait before the retry; jitter adds a random part up to the same again

# Worth trying again: the same request can work a moment later.
TRANSIENT_ERRORS = (openai.RateLimitError, openai.InternalServerError, openai.APITimeoutError)


def build_llm(
    settings: Settings,
    *,
    http_client: httpx2.Client | None = None,
    retry_wait_s: float = RETRY_WAIT_S,
) -> Runnable[LanguageModelInput, BaseMessage]:
    """Groq with one retry on transient errors, and Gemini, retried the same way, when Groq still fails.

    `http_client` and `retry_wait_s` exist for the tests: a fake transport and no wait.
    """
    groq = _chat_model(
        "groq",
        settings.groq_base_url,
        settings.groq_model,
        settings.groq_api_key,
        "GROQ_API_KEY",
        http_client,
    )
    gemini = _chat_model(
        "gemini",
        settings.gemini_base_url,
        settings.gemini_model,
        settings.gemini_api_key,
        "GEMINI_API_KEY",
        http_client,
    )
    # The listeners sit outside the retry, so each provider logs once, after its last attempt.
    # The caller gets Groq's error when both fail, so each provider logs its own.
    groq_logged = _retry_once(groq, retry_wait_s).with_listeners(
        on_error=_log_error(logging.WARNING, "Groq failed: %s")
    )
    gemini_logged = _retry_once(gemini, retry_wait_s).with_listeners(
        on_error=_log_error(logging.ERROR, "Gemini failed too: %s")
    )
    # Any provider error moves to Gemini; a bug in our own code (a TypeError, say) does not.
    return groq_logged.with_fallbacks([gemini_logged], exceptions_to_handle=(openai.APIError,))


def with_groq_down(settings: Settings) -> Settings:
    """Point Groq at a closed local port, so every call fails at once and Gemini answers.

    The `--groq-down` flag of the command-line tools: the only way to check Gemini's
    key, model and endpoint before Groq really fails. The request never leaves the
    machine, so it needs no Groq key.
    """
    return settings.model_copy(update={"groq_base_url": CLOSED_PORT, "groq_api_key": SecretStr("unused")})


def _chat_model(
    provider: str,
    base_url: str,
    model: str,
    api_key: SecretStr | None,
    key_name: str,
    http_client: httpx2.Client | None,
) -> ChatOpenAI:
    if api_key is None or not api_key.get_secret_value():
        raise ValueError(f"{key_name} is not set: add it to .env")
    return ChatOpenAI(
        model=model,
        base_url=base_url,
        api_key=api_key,
        timeout=TIMEOUT_S,
        max_retries=0,  # .with_retry() above is the only retry layer (ADR 0009)
        http_client=http_client,
        # Both clients are ChatOpenAI, so LangSmith would label both "openai".
        metadata={"ls_provider": provider},
    )


def _retry_once(model: ChatOpenAI, retry_wait_s: float) -> Runnable[LanguageModelInput, BaseMessage]:
    """Try once more after a transient error (ADR 0008); any other error goes up at once."""
    return model.with_retry(
        retry_if_exception_type=TRANSIENT_ERRORS,
        stop_after_attempt=ATTEMPTS,
        # With a single retry the exponential part never grows: the wait is retry_wait_s
        # plus jitter, so many clients hitting a 429 together do not retry in step.
        wait_exponential_jitter=True,
        # tenacity renamed "initial" to "multiplier"; LangChain passes these through as they are.
        exponential_jitter_params={"multiplier": retry_wait_s, "jitter": retry_wait_s},
    )


def _log_error(level: int, message: str) -> Callable[[Run], None]:
    """A listener that logs a failed call. Provider errors carry no keys and no personal data."""

    def log(run: Run) -> None:
        # LangChain stores the error as repr(error) followed by its traceback: keep the first part.
        logger.log(level, message, (run.error or "").split("Traceback", 1)[0])

    return log
