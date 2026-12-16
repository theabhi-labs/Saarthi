"""Conversation context validation and size budgeting policy."""

from __future__ import annotations

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.schemas import ChatGenerationRequest, ConversationTurnMessage


def build_bounded_context(
    request: ChatGenerationRequest,
    *,
    max_history_turns: int,
    max_context_chars: int,
    max_message_chars: int,
) -> list[ConversationTurnMessage]:
    """Validate message sizes and retain the most recent history within configured bounds."""
    if len(request.message) > max_message_chars:
        raise AIProviderError(
            code=AIErrorCode.CONTEXT_TOO_LARGE,
            safe_message=(
                f"Message exceeds maximum allowed length of {max_message_chars} characters."
            ),
            http_status=422,
            retryable=False,
        )

    remaining_budget = max_context_chars - len(request.message)
    if remaining_budget < 0:
        raise AIProviderError(
            code=AIErrorCode.CONTEXT_TOO_LARGE,
            safe_message="Request exceeds maximum total context budget.",
            http_status=422,
            retryable=False,
        )

    # Keep only the latest `max_history_turns` turns that fit inside `remaining_budget`
    candidate_history = request.history[-max_history_turns:] if max_history_turns > 0 else []
    selected_reversed: list[ConversationTurnMessage] = []
    for turn in reversed(candidate_history):
        turn_len = len(turn.content)
        if turn_len > remaining_budget:
            break
        selected_reversed.append(turn)
        remaining_budget -= turn_len

    selected = list(reversed(selected_reversed))
    selected.append(ConversationTurnMessage(role="user", content=request.message))
    return selected
