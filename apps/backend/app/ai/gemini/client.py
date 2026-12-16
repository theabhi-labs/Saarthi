"""Thin factory wrapper around the official google.genai.Client."""

from __future__ import annotations

from google import genai
from google.genai import types


def create_gemini_client(*, api_key: str, timeout_seconds: float) -> genai.Client:
    """Instantiate a Gemini API client with explicit millisecond request timeout."""
    timeout_ms = max(10_000, int(timeout_seconds * 1000))
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=timeout_ms),
    )
