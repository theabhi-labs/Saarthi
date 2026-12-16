"""Windows 10/11 OneCore Text-to-Speech provider backed natively by PyWinRT."""

from __future__ import annotations

import asyncio
import base64
import contextlib
from typing import Any

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.voice.schemas import (
    VoiceCatalogResponse,
    VoiceOption,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
)

_TTS_TIMEOUT_SECONDS = 10.0


def _contains_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def _gender_label(raw_gender: Any) -> str:
    text = str(raw_gender).lower()
    if "female" in text or text.endswith("1"):
        return "female"
    if "male" in text or text.endswith("0"):
        return "male"
    return "unknown"


def _load_winrt_types() -> tuple[Any, Any]:
    """Lazily import PyWinRT classes so non-Windows/mock runs stay dependency-free at boot."""
    try:
        from winrt.windows.media.speechsynthesis import SpeechSynthesizer
        from winrt.windows.storage.streams import DataReader
    except Exception as exc:  # pragma: no cover - platform dependent
        raise AIProviderError(
            code=AIErrorCode.PROVIDER_UNAVAILABLE,
            safe_message="Windows WinRT SpeechSynthesis runtime is unavailable on this host.",
            http_status=503,
            retryable=False,
        ) from exc
    return SpeechSynthesizer, DataReader


def _pick_preferred_voice(
    voices: list[Any],
    *,
    requested_voice_id: str | None,
    wants_hindi: bool,
    language_hint: str,
) -> tuple[Any, bool, str | None]:
    """Select exact/best voice with explicit fallback flags when hi-IN or voice_id is missing."""
    if not voices:
        raise AIProviderError(
            code=AIErrorCode.PROVIDER_UNAVAILABLE,
            safe_message="No Windows OneCore text-to-speech voices are installed on this system.",
            http_status=503,
            retryable=False,
        )

    if requested_voice_id:
        exact = next((v for v in voices if v.id == requested_voice_id), None)
        if exact is not None:
            if wants_hindi and not str(exact.language).lower().startswith("hi"):
                return (
                    exact,
                    True,
                    f"Selected voice ({exact.display_name}) does not natively use hi-IN.",
                )
            return exact, False, None

    if wants_hindi:
        hi_voice = next((v for v in voices if str(v.language).lower().startswith("hi")), None)
        if hi_voice is not None:
            return hi_voice, False, None

        fallback = (
            next((v for v in voices if str(v.language).lower() == "en-in"), None)
            or next((v for v in voices if str(v.language).lower().startswith("en")), None)
            or voices[0]
        )
        reason = (
            f"Requested voice not found; using {fallback.display_name} ({fallback.language})."
            if requested_voice_id
            else (
                f"No Windows Hindi (hi-IN) speech voice is installed on this PC; "
                f"using {fallback.display_name} ({fallback.language})."
            )
        )
        return fallback, True, reason

    # Auto / English preference: Indian English (en-IN) first for natural Hinglish terms -> en-US
    chosen = (
        next((v for v in voices if str(v.language).lower() == "en-in"), None)
        or next((v for v in voices if str(v.language).lower() == "en-us"), None)
        or next((v for v in voices if str(v.language).lower().startswith("en")), None)
        or voices[0]
    )
    if requested_voice_id:
        return (
            chosen,
            True,
            f"Requested voice not installed; using {chosen.display_name} ({chosen.language}).",
        )
    if language_hint == "en" and not str(chosen.language).lower().startswith("en"):
        return chosen, True, f"No English OS voice found; using {chosen.display_name}."
    return chosen, False, None


async def _await_winrt_op(op: Any, cancel_event: asyncio.Event | None) -> Any:
    """Await a WinRT IAsyncOperation cooperatively, calling op.cancel() on cancellation."""
    if cancel_event is not None and cancel_event.is_set():
        with contextlib.suppress(Exception):
            op.cancel()
        raise AIProviderError(
            code=AIErrorCode.REQUEST_CANCELLED,
            safe_message="Speech synthesis cancelled.",
            http_status=499,
            retryable=False,
        )

    op_task: asyncio.Task[Any] = asyncio.create_task(asyncio.sleep(0))
    op_task.cancel()  # Unused placeholder replaced below

    async def _run() -> Any:
        return await op

    op_task = asyncio.create_task(_run())
    cancel_task: asyncio.Task[bool] | None = (
        asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
    )

    try:
        if cancel_task is None:
            return await op_task
        done, _ = await asyncio.wait({op_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED)
        if cancel_task in done:
            with contextlib.suppress(Exception):
                op.cancel()
            op_task.cancel()
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Speech synthesis cancelled.",
                http_status=499,
                retryable=False,
            )
        cancel_task.cancel()
        return await op_task
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            op.cancel()
        raise
    finally:
        if not op_task.done():
            op_task.cancel()
        if cancel_task is not None and not cancel_task.done():
            cancel_task.cancel()


class WindowsOneCoreTTSProvider:
    """In-process Windows 10/11 OneCore SpeechSynthesizer backed by PyWinRT."""

    @property
    def provider_id(self) -> str:
        return "windows-oncore"

    def list_voices(self) -> VoiceCatalogResponse:
        try:
            speech_synth_cls, _ = _load_winrt_types()
            raw_voices = list(speech_synth_cls.all_voices)
            default_voice = speech_synth_cls.default_voice
            default_id = str(default_voice.id) if default_voice is not None else ""
        except AIProviderError as exc:
            return VoiceCatalogResponse(
                provider=self.provider_id,
                voices=[],
                hindi_available=False,
                fallback_notice=exc.safe_message,
            )

        options: list[VoiceOption] = [
            VoiceOption(
                id=str(v.id),
                name=str(v.display_name),
                language=str(v.language),
                gender=_gender_label(v.gender),
                is_default=(str(v.id) == default_id),
            )
            for v in raw_voices
        ]
        hindi_available = any(v.language.lower().startswith("hi") for v in options)
        notice = (
            None
            if hindi_available
            else (
                "No Windows Hindi (hi-IN) voice pack is installed on this PC. "
                "Install Hindi Speech in Windows Settings > Time & Language for native Devanagari "
                "pronunciation; otherwise en-IN fallback is used."
            )
        )
        return VoiceCatalogResponse(
            provider=self.provider_id,
            voices=options,
            hindi_available=hindi_available,
            fallback_notice=notice,
        )

    async def synthesize(
        self,
        request: VoiceSynthesizeRequest,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> VoiceSynthesizeResponse:
        speech_synth_cls, data_reader_cls = _load_winrt_types()

        synth: Any = None
        stream: Any = None
        reader: Any = None

        try:
            synth = speech_synth_cls()
            all_voices = list(speech_synth_cls.all_voices)
            wants_hindi = request.language_hint == "hi" or _contains_devanagari(request.text)
            chosen_voice, fallback_used, fallback_reason = _pick_preferred_voice(
                all_voices,
                requested_voice_id=request.voice_id,
                wants_hindi=wants_hindi,
                language_hint=request.language_hint,
            )
            synth.voice = chosen_voice
            synth.options.speaking_rate = float(request.speed)

            async with asyncio.timeout(_TTS_TIMEOUT_SECONDS):
                stream = await _await_winrt_op(
                    synth.synthesize_text_to_stream_async(request.text),
                    cancel_event,
                )
                size = int(stream.size)
                reader = data_reader_cls(stream.get_input_stream_at(0))
                await _await_winrt_op(reader.load_async(size), cancel_event)
                buf = bytearray(size)
                reader.read_bytes(buf)

            wav_b64 = base64.b64encode(bytes(buf)).decode("ascii")
            return VoiceSynthesizeResponse(
                session_id=request.session_id,
                audio_base64=wav_b64,
                mime_type="audio/wav",
                voice_id=str(chosen_voice.id),
                voice_name=str(chosen_voice.display_name),
                voice_language=str(chosen_voice.language),
                provider=self.provider_id,
                fallback_used=fallback_used,
                fallback_reason=fallback_reason,
            )
        except AIProviderError:
            raise
        except TimeoutError as exc:
            raise AIProviderError(
                code=AIErrorCode.NETWORK_TIMEOUT,
                safe_message="Windows speech synthesis timed out.",
                http_status=504,
                retryable=True,
            ) from exc
        except asyncio.CancelledError as exc:
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Speech synthesis cancelled.",
                http_status=499,
                retryable=False,
            ) from exc
        except Exception as exc:
            raise AIProviderError(
                code=AIErrorCode.PROVIDER_UNAVAILABLE,
                safe_message="Windows speech synthesis failed to generate audio.",
                http_status=503,
                retryable=False,
            ) from exc
        finally:
            for handle in (reader, stream, synth):
                if handle is not None:
                    with contextlib.suppress(Exception):
                        handle.close()
