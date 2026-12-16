"""Factory instantiating the configured AIProvider from validated backend settings."""

from __future__ import annotations

from app.ai.base import AIProvider
from app.ai.gemini.provider import GeminiProvider
from app.ai.mock_provider import MockAIProvider
from app.core.config import AppSettings


def create_ai_provider(settings: AppSettings) -> AIProvider:
    """Create the configured AI provider adapter without coupling routes to any SDK."""
    if settings.ai_provider == "mock":
        return MockAIProvider(
            max_history_turns=settings.max_history_turns,
            max_context_chars=settings.max_context_chars,
            max_message_chars=settings.max_message_chars,
        )

    return GeminiProvider(
        api_key=settings.resolved_gemini_api_key(),
        default_model=settings.gemini_model,
        timeout_seconds=settings.request_timeout_seconds,
        max_retries=settings.max_retries,
        max_history_turns=settings.max_history_turns,
        max_context_chars=settings.max_context_chars,
        max_message_chars=settings.max_message_chars,
    )
