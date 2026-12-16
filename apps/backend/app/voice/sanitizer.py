"""Markdown/URL speech sanitization and bounded sentence splitting for TTS."""

from __future__ import annotations

import re

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
_RAW_URL_RE = re.compile(r"https?://\S+")
_MARKDOWN_PREFIX_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+|>\s+)", re.MULTILINE)
_EMPHASIS_RE = re.compile(r"(\*{1,3}|_{1,3}|~~)")
_MULTISPACE_RE = re.compile(r"\s+")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?।])\s+")


def sanitize_for_speech(text: str) -> str:
    """Strip Markdown syntax, code blocks, and raw URLs before spoken synthesis."""
    cleaned = _FENCED_CODE_RE.sub(" code block omitted. ", text)
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = _RAW_URL_RE.sub("link", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MARKDOWN_PREFIX_RE.sub("", cleaned)
    cleaned = _EMPHASIS_RE.sub("", cleaned)
    cleaned = cleaned.replace("|", " ")
    cleaned = _MULTISPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def split_into_bounded_chunks(text: str, *, max_chunk_chars: int = 300) -> list[str]:
    """Sanitize and split text along sentence boundaries into chunks <= max_chunk_chars."""
    sanitized = sanitize_for_speech(text)
    if not sanitized:
        return []

    sentences = [part.strip() for part in _SENTENCE_BOUNDARY_RE.split(sanitized) if part.strip()]
    chunks: list[str] = []

    for sentence in sentences:
        if len(sentence) <= max_chunk_chars:
            chunks.append(sentence)
            continue

        # Split long sentences along word boundaries cleanly
        words = sentence.split(" ")
        current = ""
        for word in words:
            if not word:
                continue
            if len(word) > max_chunk_chars:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(word[:max_chunk_chars])
                continue
            candidate = f"{current} {word}".strip() if current else word
            if len(candidate) <= max_chunk_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = word
        if current:
            chunks.append(current)

    return chunks
