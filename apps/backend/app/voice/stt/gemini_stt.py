"""Gemini multimodal audio transcription adapter behind STTProvider."""

from __future__ import annotations

import asyncio

from google.genai import types

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.gemini.client import create_gemini_client
from app.ai.gemini.streaming import map_gemini_exception
from app.core.config import AppSettings
from app.voice.schemas import VoiceLanguage, VoiceTranscribeResponse


def _build_stt_instruction(language: VoiceLanguage) -> str:
    if language == "hi":
        return (
            "Transcribe the user's spoken audio accurately into Hindi (Devanagari script) or "
            "natural Hinglish if English words are mixed. Return ONLY the exact spoken transcript "
            "with no commentary, prefixes, or timestamps. If no intelligible speech is present, "
            "return an empty string."
        )
    if language == "en":
        return (
            "Transcribe the user's spoken English audio accurately. Return ONLY the exact spoken "
            "transcript with no commentary, prefixes, or timestamps. If no intelligible speech is "
            "present, return an empty string."
        )
    return (
        "Auto-detect whether the user is speaking English, Hindi, or Hinglish code-switching, "
        "and transcribe the spoken audio faithfully in its natural language script. Return ONLY "
        "the spoken transcript with no commentary or timestamps. If no intelligible speech is "
        "present, return an empty string."
    )


class GeminiSTTProvider:
    """Speech-to-Text provider using Gemini inline WAV transcription via google-genai."""

    def __init__(self, settings: AppSettings) -> None:
        self._settings = settings

    @property
    def provider_id(self) -> str:
        return "gemini"

    async def transcribe(
        self,
        wav_bytes: bytes,
        *,
        session_id: str,
        duration_ms: int,
        language: VoiceLanguage = "auto",
        cancel_event: asyncio.Event | None = None,
    ) -> VoiceTranscribeResponse:
        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Voice transcription cancelled.",
                http_status=499,
                retryable=False,
            )

        api_key = self._settings.resolved_gemini_api_key()
        if not api_key:
            raise AIProviderError(
                code=AIErrorCode.MISSING_CREDENTIALS,
                safe_message="Gemini API key is not configured in the local backend environment.",
                http_status=401,
                retryable=False,
            )

        client = create_gemini_client(
            api_key=api_key,
            timeout_seconds=self._settings.voice_request_timeout_seconds,
        )
        instruction = _build_stt_instruction(language)

        async def _run_call() -> str:
            response = await client.aio.models.generate_content(
                model=self._settings.gemini_model,
                contents=[
                    types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                    instruction,
                ],
                config=types.GenerateContentConfig(temperature=0.0),
            )
            return (response.text or "").strip()

        call_task = asyncio.create_task(_run_call())
        cancel_task: asyncio.Task[bool] | None = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )

        try:
            async with asyncio.timeout(self._settings.voice_request_timeout_seconds):
                if cancel_task is None:
                    transcript = await call_task
                else:
                    done, _ = await asyncio.wait(
                        {call_task, cancel_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if cancel_task in done:
                        call_task.cancel()
                        raise AIProviderError(
                            code=AIErrorCode.REQUEST_CANCELLED,
                            safe_message="Voice transcription cancelled.",
                            http_status=499,
                            retryable=False,
                        )
                    cancel_task.cancel()
                    transcript = await call_task
        except AIProviderError:
            raise
        except Exception as exc:
            raise map_gemini_exception(exc) from exc
        finally:
            if not call_task.done():
                call_task.cancel()
            if cancel_task is not None and not cancel_task.done():
                cancel_task.cancel()

        return VoiceTranscribeResponse(
            session_id=session_id,
            transcript=transcript,
            language_detected=language,
            provider=self.provider_id,
            model=self._settings.gemini_model,
            duration_ms=duration_ms,
        )
