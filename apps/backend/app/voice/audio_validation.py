"""Independent RIFF/WAVE header, format, size, and duration validator."""

from __future__ import annotations

import base64
import binascii
import struct
from dataclasses import dataclass

MAX_AUDIO_BYTES = 2_097_152  # 2 MiB hard cap
MAX_AUDIO_DURATION_MS = 45_000
MIN_AUDIO_DURATION_MS = 100
TARGET_SAMPLE_RATE = 16_000
TARGET_CHANNELS = 1
TARGET_BITS_PER_SAMPLE = 16
DURATION_TOLERANCE_MS = 500


class VoiceAudioValidationError(Exception):
    """Raised when uploaded audio violates size, WAV format, or duration integrity rules."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ValidatedWavAudio:
    """Normalized valid 16 kHz mono 16-bit PCM WAV bytes with verified duration."""

    wav_bytes: bytes
    computed_duration_ms: int
    data_byte_length: int


def decode_and_validate_wav(
    *,
    audio_base64: str,
    claimed_duration_ms: int,
) -> ValidatedWavAudio:
    """Decode base64 audio and strictly enforce RIFF/WAVE 16kHz mono 16-bit PCM bounds."""
    if len(audio_base64) > 2_850_000:
        raise VoiceAudioValidationError(
            "AUDIO_TOO_LARGE",
            "Encoded audio payload exceeds the maximum 2 MB limit.",
        )

    try:
        raw = base64.b64decode(audio_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VoiceAudioValidationError(
            "MALFORMED_AUDIO",
            "Audio payload is not valid base64 data.",
        ) from exc

    if len(raw) < 44:
        raise VoiceAudioValidationError(
            "MALFORMED_AUDIO",
            "WAV audio payload is truncated or smaller than 44 bytes.",
        )

    if len(raw) > MAX_AUDIO_BYTES:
        raise VoiceAudioValidationError(
            "AUDIO_TOO_LARGE",
            f"Audio size exceeds maximum {MAX_AUDIO_BYTES} byte limit.",
        )

    riff_id, riff_size, wave_id = struct.unpack_from("<4sI4s", raw, 0)
    if riff_id != b"RIFF" or wave_id != b"WAVE":
        raise VoiceAudioValidationError(
            "MALFORMED_AUDIO",
            "Audio file does not contain a valid RIFF/WAVE header.",
        )

    if riff_size + 8 > len(raw):
        raise VoiceAudioValidationError(
            "MALFORMED_AUDIO",
            "RIFF header declares a length larger than the actual audio payload.",
        )

    offset = 12
    fmt_found = False
    data_size: int | None = None
    audio_format = 0
    num_channels = 0
    sample_rate = 0
    bits_per_sample = 0

    while offset + 8 <= len(raw):
        chunk_id, chunk_size = struct.unpack_from("<4sI", raw, offset)
        chunk_data_start = offset + 8
        chunk_data_end = chunk_data_start + chunk_size
        if chunk_data_end > len(raw):
            raise VoiceAudioValidationError(
                "MALFORMED_AUDIO",
                "WAV subchunk exceeds actual buffer boundaries.",
            )

        if chunk_id == b"fmt ":
            if chunk_size < 16:
                raise VoiceAudioValidationError(
                    "MALFORMED_AUDIO",
                    "WAV fmt chunk is smaller than required 16 bytes.",
                )
            audio_format, num_channels, sample_rate, _byte_rate, _block_align, bits_per_sample = (
                struct.unpack_from("<HHIIHH", raw, chunk_data_start)
            )
            fmt_found = True
        elif chunk_id == b"data":
            data_size = chunk_size
            break

        # RIFF chunks are word-aligned (padded to even size)
        offset = chunk_data_end + (chunk_size % 2)

    if not fmt_found or data_size is None:
        raise VoiceAudioValidationError(
            "MALFORMED_AUDIO",
            "WAV payload is missing mandatory fmt or data subchunks.",
        )

    if audio_format != 1:
        raise VoiceAudioValidationError(
            "UNSUPPORTED_AUDIO_FORMAT",
            "Only uncompressed PCM WAV audio (format=1) is accepted.",
        )

    if (
        num_channels != TARGET_CHANNELS
        or sample_rate != TARGET_SAMPLE_RATE
        or bits_per_sample != TARGET_BITS_PER_SAMPLE
    ):
        raise VoiceAudioValidationError(
            "UNSUPPORTED_AUDIO_FORMAT",
            "Audio must be 16000 Hz mono 16-bit PCM WAV.",
        )

    bytes_per_ms = (TARGET_SAMPLE_RATE * TARGET_CHANNELS * (TARGET_BITS_PER_SAMPLE // 8)) / 1000.0
    computed_duration_ms = round(data_size / bytes_per_ms)

    if computed_duration_ms < MIN_AUDIO_DURATION_MS or computed_duration_ms > MAX_AUDIO_DURATION_MS:
        raise VoiceAudioValidationError(
            "AUDIO_DURATION_OUT_OF_RANGE",
            (
                f"Audio duration must be between {MIN_AUDIO_DURATION_MS}ms "
                f"and {MAX_AUDIO_DURATION_MS}ms."
            ),
        )

    if abs(computed_duration_ms - claimed_duration_ms) > DURATION_TOLERANCE_MS:
        raise VoiceAudioValidationError(
            "DURATION_METADATA_MISMATCH",
            "Declared audio duration does not match encoded PCM sample length.",
        )

    return ValidatedWavAudio(
        wav_bytes=raw,
        computed_duration_ms=computed_duration_ms,
        data_byte_length=data_size,
    )
