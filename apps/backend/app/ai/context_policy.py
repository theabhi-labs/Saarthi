"""Conversation context validation and size budgeting policy."""

from __future__ import annotations

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.schemas import ChatGenerationRequest, ConversationTurnMessage
from app.memory.retriever import shrink_memory_context_block_to_fit


def build_bounded_context(
    request: ChatGenerationRequest,
    *,
    max_history_turns: int,
    max_context_chars: int,
    max_message_chars: int,
    memory_context_chars: int = 0,
) -> list[ConversationTurnMessage]:
    """
    Validate current message limits and retain most recent history within:
    effective_remaining_for_history = max_context_chars - message_chars - memory_context_chars
    """
    if len(request.message) > max_message_chars:
        raise AIProviderError(
            code=AIErrorCode.CONTEXT_TOO_LARGE,
            safe_message=(
                f"Message exceeds maximum allowed length of {max_message_chars} characters."
            ),
            http_status=422,
            retryable=False,
        )

    if len(request.message) > max_context_chars:
        raise AIProviderError(
            code=AIErrorCode.CONTEXT_TOO_LARGE,
            safe_message="Request exceeds maximum total context budget.",
            http_status=422,
            retryable=False,
        )

    effective_remaining_for_history = max(
        0,
        max_context_chars - len(request.message) - max(0, memory_context_chars),
    )

    # Keep only the latest `max_history_turns` turns that fit inside remaining history budget
    candidate_history = request.history[-max_history_turns:] if max_history_turns > 0 else []
    selected_reversed: list[ConversationTurnMessage] = []
    remaining_budget = effective_remaining_for_history
    for turn in reversed(candidate_history):
        turn_len = len(turn.content)
        if turn_len > remaining_budget:
            break
        selected_reversed.append(turn)
        remaining_budget -= turn_len

    selected = list(reversed(selected_reversed))
    selected.append(ConversationTurnMessage(role="user", content=request.message))
    return selected


def fit_memory_and_bounded_context(
    request: ChatGenerationRequest,
    *,
    memory_context: str | None,
    max_history_turns: int,
    max_context_chars: int,
    max_message_chars: int,
) -> tuple[str | None, list[ConversationTurnMessage]]:
    """
    Coordinate optional <user_memory_context> with conversation budget without shrinking
    the maximum allowed user message or failing valid user prompts if memory exceeds budget.
    """
    if len(request.message) > max_message_chars:
        raise AIProviderError(
            code=AIErrorCode.CONTEXT_TOO_LARGE,
            safe_message=(
                f"Message exceeds maximum allowed length of {max_message_chars} characters."
            ),
            http_status=422,
            retryable=False,
        )

    available_after_message = max_context_chars - len(request.message)
    if available_after_message < 0:
        raise AIProviderError(
            code=AIErrorCode.CONTEXT_TOO_LARGE,
            safe_message="Request exceeds maximum total context budget.",
            http_status=422,
            retryable=False,
        )

    fitted_memory = memory_context
    if fitted_memory and len(fitted_memory) > available_after_message:
        fitted_memory = shrink_memory_context_block_to_fit(fitted_memory, available_after_message)

    bounded_turns = build_bounded_context(
        request,
        max_history_turns=max_history_turns,
        max_context_chars=max_context_chars,
        max_message_chars=max_message_chars,
        memory_context_chars=len(fitted_memory) if fitted_memory else 0,
    )
    return fitted_memory, bounded_turns
