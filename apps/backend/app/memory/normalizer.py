"""Category normalization and Hinglish/English/Devanagari bilingual token normalization."""

from __future__ import annotations

import re

CANONICAL_MEMORY_CATEGORIES: frozenset[str] = frozenset(
    {
        "preference",
        "personal_context",
        "project_context",
        "goal",
        "fact",
        "workflow",
        "alias",
        "other",
    }
)

_CATEGORY_ALIASES: dict[str, str] = {
    "preference": "preference",
    "preferences": "preference",
    "personal context": "personal_context",
    "personal_context": "personal_context",
    "personal-context": "personal_context",
    "project context": "project_context",
    "project_context": "project_context",
    "project-context": "project_context",
    "goal": "goal",
    "goals": "goal",
    "fact": "fact",
    "facts": "fact",
    "workflow": "workflow",
    "workflows": "workflow",
    "alias": "alias",
    "aliases": "alias",
    "other": "other",
}

# Lightweight deterministic Hinglish / English / Devanagari normalization & synonyms (ADR-004).
_SPELLING_CANONICAL: dict[str, str] = {
    "mei": "mein",
    "mai": "mein",
    "kr": "karo",
    "kardo": "karo",
    "mjhe": "mujhe",
    "btao": "batao",
    "chota": "chhota",
    "chote": "chhota",
    "pasnd": "pasand",
    "kal": "kal",
    "आज": "aaj",
    "कल": "kal",
    "नाम": "naam",
    "बजट": "budget",
    "प्रोजेक्ट": "project",
    "पसंद": "pasand",
    "भाषा": "language",
    "हिंदी": "hindi",
    "हिंग्लिश": "hinglish",
}

_BILINGUAL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "kal": ("tomorrow", "yesterday"),
    "tomorrow": ("kal",),
    "aaj": ("today",),
    "today": ("aaj",),
    "naam": ("name",),
    "name": ("naam",),
    "kharcha": ("budget", "expense"),
    "paise": ("budget", "expense"),
    "budget": ("kharcha", "paise"),
    "kaam": ("project", "work"),
    "project": ("kaam",),
    "pasand": ("prefer", "preference", "like"),
    "prefer": ("pasand",),
    "short": ("concise", "chhota"),
    "concise": ("short", "chhota"),
    "chhota": ("short", "concise"),
    "hindi": ("hinglish",),
    "hinglish": ("hindi",),
    "folder": ("directory",),
    "directory": ("folder",),
}

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


def normalize_category_name(raw: str) -> str:
    """Map human-readable or snake_case memory category labels to canonical DB values."""
    cleaned = " ".join(raw.strip().lower().split())
    mapped = _CATEGORY_ALIASES.get(cleaned)
    if mapped is None or mapped not in CANONICAL_MEMORY_CATEGORIES:
        allowed = ", ".join(sorted(CANONICAL_MEMORY_CATEGORIES))
        raise ValueError(f"Unsupported memory category '{raw}'. Allowed: {allowed}.")
    return mapped


def build_normalized_keywords(content: str, entities: list[str] | None = None) -> str:
    """
    Generate bilingual normalized keywords stored alongside memory_items for fast offline FTS5
    English/Hinglish/Devanagari recall without local embeddings.
    """
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        if tok and tok not in seen and len(tokens) < 64:
            seen.add(tok)
            tokens.append(tok)

    raw_sources = [content, *(entities or [])]
    for src in raw_sources:
        for match in _WORD_RE.finditer(src.lower()):
            raw_tok = match.group(0)
            canon = _SPELLING_CANONICAL.get(raw_tok, raw_tok)
            _add(raw_tok)
            _add(canon)
            for syn in _BILINGUAL_SYNONYMS.get(canon, ()):
                _add(syn)

    return " ".join(tokens)


def expand_search_query_for_fts(raw_query: str) -> str:
    """
    Normalize Hinglish variants and append bounded bilingual synonyms before FTS5 quoting.
    Safe against FTS5 operators because output still passes through build_safe_fts5_match_query().
    """
    expanded: list[str] = []
    seen: set[str] = set()
    for match in _WORD_RE.finditer(raw_query.lower()):
        tok = match.group(0)
        canon = _SPELLING_CANONICAL.get(tok, tok)
        for item in (tok, canon, *_BILINGUAL_SYNONYMS.get(canon, ())[:2]):
            if item not in seen and len(expanded) < 16:
                seen.add(item)
                expanded.append(item)
    return " ".join(expanded)
