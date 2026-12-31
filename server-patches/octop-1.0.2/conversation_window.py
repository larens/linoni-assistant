"""Limit model-facing conversation history to the most recent turns."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import HumanMessage, SystemMessage


DEFAULT_KEEP_TURNS = 2


def trim_conversation_window(
    messages: list[Any],
    *,
    keep_turns: int = DEFAULT_KEEP_TURNS,
) -> list[Any]:
    """Keep the current user turn plus the previous ``keep_turns`` turns.

    A turn starts at a HumanMessage, so slicing at a human boundary also keeps
    the assistant/tool messages belonging to retained turns and never leaves an
    orphaned tool result behind.
    """
    if keep_turns < 0 or not messages:
        return list(messages)

    human_indices = [
        index for index, message in enumerate(messages) if isinstance(message, HumanMessage)
    ]
    if len(human_indices) <= keep_turns:
        return list(messages)

    start = human_indices[-(keep_turns + 1)]
    leading_system = [
        message for message in messages[:start] if isinstance(message, SystemMessage)
    ]
    return [*leading_system, *messages[start:]]


class ConversationWindowMiddleware(AgentMiddleware[Any, Any]):
    """Trim only the model request; persisted thread history stays complete."""

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        messages = trim_conversation_window(list(request.messages or []))
        if len(messages) != len(request.messages or []):
            request = request.override(messages=messages)
        return handler(request)

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        messages = trim_conversation_window(list(request.messages or []))
        if len(messages) != len(request.messages or []):
            request = request.override(messages=messages)
        return await handler(request)


__all__ = [
    "ConversationWindowMiddleware",
    "DEFAULT_KEEP_TURNS",
    "trim_conversation_window",
]
