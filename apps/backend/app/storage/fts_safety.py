"""Safe parameterized SQLite FTS5 query sanitizer."""

from __future__ import annotations

import unicodedata

_FTS_OPERATORS = frozenset({"and", "or", "not", "near"})


def _tokenize_safe_fts_words(raw_query: str) -> list[str]:
    tokens: list[str] = []
    buf: list[str] = []
    for ch in raw_query.lower():
        if ch == "_":
            if buf:
                tokens.append("".join(buf))
                buf.clear()
            continue
        is_mark = unicodedata.category(ch).startswith("M")
        if ch.isalnum() or (buf and (is_mark or ch == "\u200d")):
            buf.append(ch)
        else:
            if buf:
                tokens.append("".join(buf))
                buf.clear()
    if buf:
        tokens.append("".join(buf))
    return tokens


def build_safe_fts5_match_query(raw_query: str, *, max_terms: int = 16) -> str | None:
    """
    Convert untrusted user search text into a double-quoted FTS5 OR query.
    Strips all FTS5 syntax metacharacters (`*`, `\"`, `:`, `^`, `(`, `)`) and operators
    (`AND`/`OR`/`NOT`/`NEAR`) while preserving Unicode combining marks (e.g., Devanagari
    matras) so arbitrary input can never inject or crash FTS5 MATCH.
    """
    tokens: list[str] = []
    seen: set[str] = set()
    capped = max(1, min(max_terms, 16))
    for tok in _tokenize_safe_fts_words(raw_query):
        tok = tok.strip()
        if not tok or tok in _FTS_OPERATORS:
            continue
        if tok not in seen:
            seen.add(tok)
            escaped = tok.replace('"', "")
            tokens.append(f'"{escaped}"')
            if len(tokens) >= capped:
                break

    if not tokens:
        return None
    return " OR ".join(tokens)
