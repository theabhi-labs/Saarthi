"""Gemini model helpers and canonical-to-SDK payload translators."""

from __future__ import annotations

from google.genai import types

from app.ai.schemas import ConversationTurnMessage
from app.ai.system_prompt import SAARTHI_SYSTEM_INSTRUCTION

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

ALLOWED_GEMINI_MODEL_PREFIXES = ("gemini-",)


def resolve_gemini_model(requested_model: str | None, default_model: str) -> str:
    """Validate and resolve the Gemini model identifier."""
    candidate = (requested_model or default_model).strip()
    if not candidate.startswith(ALLOWED_GEMINI_MODEL_PREFIXES):
        raise ValueError(f"Unsupported Gemini model identifier: {candidate}")
    return candidate


def to_gemini_contents(turns: list[ConversationTurnMessage]) -> list[types.Content]:
    """Map canonical Saarthi roles ('user' | 'assistant') to Gemini ('user' | 'model')."""
    contents: list[types.Content] = []
    for turn in turns:
        gemini_role = "model" if turn.role == "assistant" else "user"
        contents.append(
            types.Content(
                role=gemini_role,
                parts=[types.Part.from_text(text=turn.content)],
            )
        )
    return contents


def build_generate_config(temperature: float | None = None) -> types.GenerateContentConfig:
    """Construct GenerateContentConfig with backend-enforced Saarthi system instruction."""
    return types.GenerateContentConfig(
        system_instruction=SAARTHI_SYSTEM_INSTRUCTION,
        temperature=0.6 if temperature is None else temperature,
    )
