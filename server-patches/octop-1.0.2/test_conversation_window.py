from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from conversation_window import trim_conversation_window


def _turn(number: int) -> list[object]:
    return [
        HumanMessage(content=f"user-{number}"),
        AIMessage(content=f"assistant-{number}"),
    ]


def test_keeps_current_and_last_two_completed_turns() -> None:
    messages = [
        SystemMessage(content="system"),
        *_turn(1),
        *_turn(2),
        *_turn(3),
        HumanMessage(content="user-4"),
    ]

    trimmed = trim_conversation_window(messages)

    assert [message.content for message in trimmed] == [
        "system",
        "user-2",
        "assistant-2",
        "user-3",
        "assistant-3",
        "user-4",
    ]


def test_keeps_tool_exchange_with_its_turn() -> None:
    messages = [
        *_turn(1),
        *_turn(2),
        HumanMessage(content="user-3"),
        AIMessage(
            content="",
            tool_calls=[{"name": "lookup", "args": {}, "id": "call-1"}],
        ),
        ToolMessage(content="tool-result", tool_call_id="call-1"),
        AIMessage(content="assistant-3"),
        HumanMessage(content="user-4"),
    ]

    trimmed = trim_conversation_window(messages)

    assert [message.content for message in trimmed] == [
        "user-2",
        "assistant-2",
        "user-3",
        "",
        "tool-result",
        "assistant-3",
        "user-4",
    ]


def test_short_history_is_unchanged() -> None:
    messages = [*_turn(1), HumanMessage(content="user-2")]
    assert trim_conversation_window(messages) == messages
