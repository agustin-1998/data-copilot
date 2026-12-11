"""Fakes shared by the agent and API tests, so they never call a model provider (ADR 0008)."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


class ScriptedModel(BaseChatModel):
    """A fake chat model: returns the scripted replies in order and records each prompt."""

    replies: list[str]
    prompts: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        self.prompts.append("\n".join(message.text for message in messages))
        if len(self.prompts) > len(self.replies):
            raise AssertionError("the model was called more times than the test expected")
        reply = AIMessage(content=self.replies[len(self.prompts) - 1])
        return ChatResult(generations=[ChatGeneration(message=reply)])
