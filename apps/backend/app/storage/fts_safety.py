"""Safe parameterized SQLite FTS5 query sanitizer."""

from __future__ import annotations

import re

_FTS_OPERATORS = frozenset({"and", "or", "not", "near"})
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def build_safe_fts5_match_query(raw_query: str, *, max_terms: int = 16) -> str | None:
    """
    Convert untrusted user search text into a double-quoted FTS5 OR query.
    Strips all FTS5 syntax metacharacters (`*`, `\"`, `:`, `^`, `(`, `)`) and operators
    (`AND`/`OR`/`NOT`/`NEAR`) so arbitrary input can never inject or crash FTS5 MATCH.
    """
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _TOKEN_RE.finditer(raw_query.lower()):
        tok = match.group(0).strip()
        if not tok or tok in _FTS_OPERATORS:
            continue
        if tok not in seen:
            seen.add(tok)
            escaped = tok.replace('"', "")
            tokens.append(f'"{escaped}"')
            if len(tokens) >= max_terms:
                break

    if not tokens:
        return None
    return " OR ".join(tokens)
