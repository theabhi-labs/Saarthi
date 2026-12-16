"""Tests for Phase 5 backend voice validation, sanitization, STT, TTS, and API routes."""

from __future__ import annotations

import asyncio
import base64
import struct
import sys

import pytest
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.mock_provider import MockAIProvider
from app.core.config import AppSettings
from app.main import create_app
from app.voice.audio_validation import (
    MAX_AUDIO_BYTES,
    VoiceAudioValidationError,
    decode_and_validate_wav,
)
from app.voice.sanitizer import sanitize_for_speech, split_into_bounded_chunks
from app.voice.schemas import VoiceSynthesizeRequest
from app.voice.stt.gemini_stt import GeminiSTTProvider
from app.voice.stt.mock_stt import MockSTTProvider
from app.voice.tts.mock_tts import MockTTSProvider, build_silent_wav_bytes
from app.voice.tts.windows_oncore import WindowsOneCoreTTSProvider
from fastapi.testclient import TestClient

_TOKEN = "b" * 64
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}


def _custom_wav(
    *,
    sample_rate: int = 16000,
    channels: int = 1,
    bits_per_sample: int = 16,
    audio_format: int = 1,
    duration_ms: int = 300,
) -> bytes:
    bytes_per_sample = bits_per_sample // 8
    num_samples = max(1, int((sample_rate * duration_ms) / 1000))
    data_size = num_samples * channels * bytes_per_sample
    byte_rate = sample_rate * channels * bytes_per_sample
    block_align = channels * bytes_per_sample
    riff_size = 36 + data_size
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        riff_size,
        b"WAVE",
        b"fmt ",
        16,
        audio_format,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        data_size,
    )
    return header + (b"\x00" * data_size)


def _client(*, simulate_no_hindi: bool = False) -> TestClient:
    settings = AppSettings(ai_provider="mock")
    app = create_app(
        settings=settings,
        provider_override=MockAIProvider(chunk_delay_seconds=0),
        stt_override=MockSTTProvider(delay_seconds=0),
        tts_override=MockTTSProvider(delay_seconds=0, simulate_no_hindi=simulate_no_hindi),
        auth_token_override=_TOKEN,
    )
    return TestClient(app, base_url="http://127.0.0.1")


def test_wav_validator_accepts_valid_16khz_mono_16bit_pcm() -> None:
    wav = build_silent_wav_bytes(duration_ms=400, sample_rate=16000)
    b64 = base64.b64encode(wav).decode("ascii")
    res = decode_and_validate_wav(audio_base64=b64, claimed_duration_ms=400)
    assert res.computed_duration_ms == 400
    assert res.wav_bytes[:4] == b"RIFF"


def test_wav_validator_rejects_malformed_wrong_format_oversized_and_mismatched() -> None:
    with pytest.raises(VoiceAudioValidationError) as exc_bad_b64:
        decode_and_validate_wav(audio_base64="not-valid-base64!!!", claimed_duration_ms=300)
    assert exc_bad_b64.value.code == "MALFORMED_AUDIO"

    with pytest.raises(VoiceAudioValidationError) as exc_bad_hdr:
        bad_hdr = base64.b64encode(b"NOTWAV" * 10).decode("ascii")
        decode_and_validate_wav(audio_base64=bad_hdr, claimed_duration_ms=300)
    assert exc_bad_hdr.value.code == "MALFORMED_AUDIO"

    with pytest.raises(VoiceAudioValidationError) as exc_44k:
        wav_44k = _custom_wav(sample_rate=44100, duration_ms=300)
        decode_and_validate_wav(
            audio_base64=base64.b64encode(wav_44k).decode("ascii"),
            claimed_duration_ms=300,
        )
    assert exc_44k.value.code == "UNSUPPORTED_AUDIO_FORMAT"

    with pytest.raises(VoiceAudioValidationError) as exc_stereo:
        wav_stereo = _custom_wav(channels=2, duration_ms=300)
        decode_and_validate_wav(
            audio_base64=base64.b64encode(wav_stereo).decode("ascii"),
            claimed_duration_ms=300,
        )
    assert exc_stereo.value.code == "UNSUPPORTED_AUDIO_FORMAT"

    with pytest.raises(VoiceAudioValidationError) as exc_mismatch:
        wav_ok = build_silent_wav_bytes(duration_ms=500)
        decode_and_validate_wav(
            audio_base64=base64.b64encode(wav_ok).decode("ascii"),
            claimed_duration_ms=5000,
        )
    assert exc_mismatch.value.code == "DURATION_METADATA_MISMATCH"

    with pytest.raises(VoiceAudioValidationError) as exc_huge:
        huge = b"RIFF" + (b"\x00" * (MAX_AUDIO_BYTES + 10))
        decode_and_validate_wav(
            audio_base64=base64.b64encode(huge).decode("ascii"),
            claimed_duration_ms=1000,
        )
    assert exc_huge.value.code == "AUDIO_TOO_LARGE"


def test_sanitizer_strips_markdown_code_urls_and_bounds_sentences() -> None:
    raw = (
        "# Heading\nNamaste **Saarthi**! Check [this link](https://example.com) and "
        "https://docs.python.org.\n```python\nprint('secret')\n```\nYeh `inline_code` hai।"
    )
    cleaned = sanitize_for_speech(raw)
    assert "```" not in cleaned
    assert "https://" not in cleaned
    assert "**" not in cleaned
    assert "code block omitted" in cleaned
    assert "this link" in cleaned

    long_text = " ".join(["word"] * 120) + ". Short tail."
    chunks = split_into_bounded_chunks(long_text, max_chunk_chars=300)
    assert len(chunks) >= 2
    assert all(len(c) <= 300 for c in chunks)


@pytest.mark.anyio
async def test_gemini_stt_fails_cleanly_without_credentials_or_when_cancelled() -> None:
    provider = GeminiSTTProvider(AppSettings(ai_provider="gemini", gemini_api_key=None))
    wav = build_silent_wav_bytes(duration_ms=250)

    cancel_ev = asyncio.Event()
    cancel_ev.set()
    with pytest.raises(AIProviderError) as exc_cancel:
        await provider.transcribe(
            wav,
            session_id="voice_cancel_1",
            duration_ms=250,
            cancel_event=cancel_ev,
        )
    assert exc_cancel.value.code == AIErrorCode.REQUEST_CANCELLED

    with pytest.raises(AIProviderError) as exc_key:
        await provider.transcribe(wav, session_id="voice_nokey_1", duration_ms=250)
    assert exc_key.value.code == AIErrorCode.MISSING_CREDENTIALS


@pytest.mark.anyio
async def test_voice_api_endpoints_auth_validation_fallback_and_cancel() -> None:
    client = _client(simulate_no_hindi=True)
    assert client.get("/api/v1/voice/voices").status_code == 401
    assert client.post("/api/v1/voice/voice_1/cancel").status_code == 401

    voices_res = client.get("/api/v1/voice/voices", headers=_AUTH)
    assert voices_res.status_code == 200
    v_data = voices_res.json()
    assert v_data["hindi_available"] is False
    assert v_data["fallback_notice"] is not None

    wav_b64 = base64.b64encode(build_silent_wav_bytes(duration_ms=300)).decode("ascii")
    transcribe_res = client.post(
        "/api/v1/voice/transcribe",
        headers=_AUTH,
        json={
            "session_id": "voice_test_01",
            "audio_base64": wav_b64,
            "mime_type": "audio/wav",
            "duration_ms": 300,
            "language": "hi",
        },
    )
    assert transcribe_res.status_code == 200
    assert "Namaste Saarthi" in transcribe_res.json()["transcript"]

    bad_wav_res = client.post(
        "/api/v1/voice/transcribe",
        headers=_AUTH,
        json={
            "session_id": "voice_bad_01",
            "audio_base64": base64.b64encode(b"INVALID_WAV_" * 10).decode("ascii"),
            "mime_type": "audio/wav",
            "duration_ms": 300,
            "language": "en",
        },
    )
    assert bad_wav_res.status_code == 422

    synth_res = client.post(
        "/api/v1/voice/synthesize",
        headers=_AUTH,
        json={
            "session_id": "voice_test_01",
            "text": "Namaste Saarthi!",
            "language_hint": "hi",
            "speed": 1.0,
        },
    )
    assert synth_res.status_code == 200
    s_data = synth_res.json()
    assert s_data["fallback_used"] is True
    assert base64.b64decode(s_data["audio_base64"])[:4] == b"RIFF"

    only_code_res = client.post(
        "/api/v1/voice/synthesize",
        headers=_AUTH,
        json={"session_id": "voice_empty_tts", "text": "   "},
    )
    assert only_code_res.status_code == 422


def test_windows_oncore_tts_handles_unavailable_voices_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = WindowsOneCoreTTSProvider()

    class _EmptySynth:
        all_voices: list[object] = []
        default_voice = None

        def close(self) -> None:
            return None

    class _FakeReader:
        pass

    monkeypatch.setattr(
        "app.voice.tts.windows_oncore._load_winrt_types",
        lambda: (_EmptySynth, _FakeReader),
    )
    catalog = provider.list_voices()
    assert catalog.voices == []
    assert catalog.hindi_available is False

    with pytest.raises(AIProviderError) as exc_no_voice:
        asyncio.run(
            provider.synthesize(VoiceSynthesizeRequest(session_id="voice_empty_os", text="Hello"))
        )
    assert exc_no_voice.value.code == AIErrorCode.PROVIDER_UNAVAILABLE


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OneCore WinRT test runs on Windows")
@pytest.mark.anyio
async def test_real_windows_oncore_winrt_voice_enumeration_and_wav_synthesis() -> None:
    provider = WindowsOneCoreTTSProvider()
    catalog = provider.list_voices()
    assert catalog.provider == "windows-oncore"
    assert len(catalog.voices) >= 1

    res = await provider.synthesize(
        VoiceSynthesizeRequest(
            session_id="voice_winrt_real",
            text="Namaste Saarthi, real Windows synthesis check.",
            language_hint="hi" if not catalog.hindi_available else "auto",
            speed=1.0,
        )
    )
    wav = base64.b64decode(res.audio_base64)
    assert wav[:4] == b"RIFF"
    assert len(wav) > 1000
    if not catalog.hindi_available:
        assert res.fallback_used is True
        assert res.fallback_reason is not None
