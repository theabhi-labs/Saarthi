"""
Bounded, privacy-first Memory Retrieval Engine for Saarthi (Phase 6 Stage 6.3).

Design guarantees:
- Strict security/policy gating before any memory-content DB query runs.
- Enforces single-user local scope (D1), normal-only sensitivity (D2), untrusted
  <user_memory_context> delimiter hardening (D3), and Incognito generation snapshots (D4).
- Pinned memories receive bounded priority ONLY when relevant (Correction C).
- Fail-closed on security/auth/session/unverified-policy failures; fail-open only on
  transient non-security storage availability or timeout failures.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import secrets
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.schemas import ConversationTurnMessage, StreamCitationItem
from app.memory.exceptions import MemoryAuthorizationError, MemoryPolicyUnavailableError
from app.memory.normalizer import (
    _BILINGUAL_SYNONYMS,
    _SPELLING_CANONICAL,
    RETRIEVAL_STOPWORDS,
    _singularize_ascii_stem,
    devanagari_roman_variants,
    devanagari_to_roman,
    extract_retrieval_query_terms,
    phonetic_skeletons,
    tokenize_unicode_words,
)
from app.memory.schemas import MemoryRetentionPolicy
from app.storage.exceptions import (
    StorageAccessDeniedError,
    StorageBusyError,
    StorageCancelledError,
    StorageError,
)
from app.storage.incognito import (
    IncognitoSessionRegistry,
    SessionModeSnapshot,
    TrustedSessionContext,
)
from app.storage.repository import MemoryRecord, StorageRepository
from app.storage.secret_guard import contains_secret_pattern

if TYPE_CHECKING:
    from app.memory.service import MemoryService

logger = logging.getLogger("saarthi.memory.retriever")

RetrievalStatus = Literal["disabled", "incognito", "empty", "ok", "failed_open"]
MatchSource = Literal["pinned", "fts5", "hybrid"]
RankingStrategy = Literal["bm25", "bm25_lexical", "hybrid"]

MEMORY_CONTEXT_OPEN_TAG = "<user_memory_context>"
MEMORY_CONTEXT_CLOSE_TAG = "</user_memory_context>"

DEFAULT_MAX_PINNED_FETCH = 10
DEFAULT_MAX_FTS_FETCH = 40
DEFAULT_MAX_INJECTED_ITEMS = 5
DEFAULT_MAX_PINNED_IN_PROMPT = 2
DEFAULT_MAX_MEMORY_PROMPT_CHARS = 2800
DEFAULT_RETRIEVAL_TIMEOUT_SECONDS = 0.25

_CONTROL_CHAR_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_USER_MEM_TAG_ANY_RE = re.compile(
    r"<\s*/?\s*user_memory_context(?:\b[^>]*)?>",
    re.IGNORECASE,
)
_TRIPLE_BACKTICK_RE = re.compile(r"```+")
_ROLE_SPOOF_RE = re.compile(
    r"(?:^|\s)(?:system|developer|assistant)\s*:|\[/?(?:system|developer|instruction)\]|"
    r"#{2,6}\s*(?:system|developer|instruction)\b",
    re.IGNORECASE,
)
_CONFLICT_CATEGORIES = frozenset({"preference", "goal", "workflow", "alias"})
_GENERIC_SUBJECT_STOPWORDS = RETRIEVAL_STOPWORDS | frozenset(
    {
        "prefer",
        "preference",
        "pasand",
        "always",
        "never",
        "want",
        "use",
        "using",
        "keep",
        "make",
        "set",
        "user",
        "replies",
        "reply",
        "answer",
        "answers",
        "response",
        "responses",
        "note",
        "notes",
        "format",
        "formatted",
        "formatting",
    }
)


@dataclass(frozen=True)
class ScoringConfig:
    """Configurable scoring parameters for ablation evaluation (benchmark-backed)."""

    strategy: RankingStrategy = "bm25_lexical"
    bm25_weight: float = 0.45
    lexical_weight: float = 0.35
    recency_weight: float = 0.12
    confidence_weight: float = 0.08
    pinned_bonus: float = 0.18
    min_score_threshold: float = 0.34
    min_bm25_lexical_score: float = 0.24
    min_bm25_only_score: float = 0.20
    min_lexical_relevance: float = 0.30
    min_pinned_lexical_relevance: float = 0.34
    recency_half_life_days: float = 45.0
    strict_lexical_gate: bool = True
    max_items: int = DEFAULT_MAX_INJECTED_ITEMS
    max_pinned_items: int = DEFAULT_MAX_PINNED_IN_PROMPT
    max_prompt_chars: int = DEFAULT_MAX_MEMORY_PROMPT_CHARS


# Production default per Stage 6.3.1 Section 7: simpler conservative-gated BM25+lexical
# matched or tied experimental hybrid on held-out evaluations without recency/pin tuning risk.
DEFAULT_SCORING_CONFIG = ScoringConfig(strategy="bm25_lexical", strict_lexical_gate=True)


@dataclass(frozen=True)
class RetrievalRequest:
    """Internal retrieval request passed by backend orchestration."""

    request_id: str
    user_message: str
    session_id: str | None = None
    recent_turns: Sequence[ConversationTurnMessage] = ()
    client_use_memory: bool = True
    trusted_context: TrustedSessionContext | None = None
    claimed_incognito: bool = False
    session_snapshot: SessionModeSnapshot | None = None


@dataclass(frozen=True)
class RetrievedMemoryItem:
    """Internal ranked memory candidate prepared for context packing."""

    memory_id: str
    category: str
    content: str
    pinned: bool
    confidence: float
    score: float
    match_source: MatchSource
    updated_at: str


class MemoryCitation(BaseModel):
    """Sanitized memory reference metadata safe for future chat citation transport."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    memory_id: str
    category: str
    snippet: str = Field(max_length=120)
    updated_at: str
    pinned: bool


@dataclass(frozen=True)
class RetrievalResult:
    """Typed outcome of MemoryRetriever.retrieve() including query telemetry and citations."""

    status: RetrievalStatus
    prompt_block: str | None
    citations: list[MemoryCitation]
    retrieved_ids: list[str]
    elapsed_ms: float
    session_snapshot: SessionModeSnapshot | None = None
    policy_queries_executed: int = 0
    candidate_queries_executed: int = 0
    items: tuple[RetrievedMemoryItem, ...] = ()


def sanitize_memory_text_for_prompt(text: str) -> str:
    """
    Defense-in-depth untrusted-text hardening:
    1. Strip control / bidi / zero-width characters.
    2. Collapse whitespace onto single-line prose so newline role-injection fails.
    3. Neutralize <user_memory_context> / </user_memory_context> variants.
    4. Escape remaining XML brackets '<' and '>' to '&lt;' / '&gt;'.
    5. Neutralize triple-backtick code fences and fake system/developer role headers.
    """
    cleaned = _CONTROL_CHAR_RE.sub("", text)
    cleaned = " ".join(cleaned.split())
    cleaned = _USER_MEM_TAG_ANY_RE.sub("[blocked_context_tag]", cleaned)
    cleaned = _TRIPLE_BACKTICK_RE.sub("'''", cleaned)
    cleaned = cleaned.replace("<", "&lt;").replace(">", "&gt;")
    cleaned = _ROLE_SPOOF_RE.sub(lambda m: f" {m.group(0).strip().replace(':', ' -')}", cleaned)
    return " ".join(cleaned.split())


def build_memory_citation(item: RetrievedMemoryItem) -> MemoryCitation:
    """Construct a sanitized <= 120 char display citation for an eligible normal memory."""
    safe = sanitize_memory_text_for_prompt(item.content)
    if len(safe) <= 120:
        snippet = safe
    else:
        cut = safe[:117].rsplit(" ", 1)[0].strip()
        snippet = f"{cut}..." if len(cut) >= 40 else f"{safe[:117].rstrip()}..."
    return MemoryCitation(
        memory_id=item.memory_id,
        category=item.category,
        snippet=snippet[:120],
        updated_at=item.updated_at,
        pinned=item.pinned,
    )


CATEGORY_DISPLAY_LABELS: dict[str, str] = {
    "preference": "Preference",
    "personal_context": "Personal Context",
    "project_context": "Project Context",
    "goal": "Goal",
    "fact": "Fact",
    "workflow": "Workflow",
    "alias": "Alias",
    "other": "Other",
}


def build_stream_citation_item(
    *,
    category: str,
    updated_at: str,
    pinned: bool,
    order_index: int,
) -> StreamCitationItem:
    """
    Construct an opaque, sanitized client citation item without exposing SQLite `memory_id`,
    memory content, snippets, scores, or internal retrieval state.
    """
    label = CATEGORY_DISPLAY_LABELS.get(category, "Memory")
    return StreamCitationItem(
        schema_version=1,
        citation_id=f"cit_{order_index}_{secrets.token_hex(8)}",
        order_index=order_index,
        category=category,
        label=label,
        updated_at=updated_at,
        pinned=bool(pinned),
    )


def format_memory_context_block(
    items: Sequence[RetrievedMemoryItem],
    *,
    max_chars: int = DEFAULT_MAX_MEMORY_PROMPT_CHARS,
) -> tuple[str | None, list[RetrievedMemoryItem]]:
    """
    Pack ranked memories whole inside <user_memory_context>...</user_memory_context>.
    Never splits an entry mid-sentence or emits unclosed delimiters.
    """
    if not items or max_chars <= len(MEMORY_CONTEXT_OPEN_TAG) + len(MEMORY_CONTEXT_CLOSE_TAG) + 8:
        return None, []

    header = f"{MEMORY_CONTEXT_OPEN_TAG}\n"
    footer = f"\n{MEMORY_CONTEXT_CLOSE_TAG}"
    overhead = len(header) + len(footer)

    lines: list[str] = []
    packed_items: list[RetrievedMemoryItem] = []
    used_chars = overhead

    for item in items:
        safe_content = sanitize_memory_text_for_prompt(item.content)
        if not safe_content:
            continue
        date_part = item.updated_at[:10] if len(item.updated_at) >= 10 else item.updated_at
        line = (
            f"- [id={item.memory_id} | category={item.category} | "
            f"updated={date_part}] {safe_content}"
        )
        extra = len(line) + (1 if lines else 0)
        if used_chars + extra > max_chars:
            break
        lines.append(line)
        packed_items.append(item)
        used_chars += extra

    if not lines:
        return None, []

    return f"{header}{'\n'.join(lines)}{footer}", packed_items


def shrink_memory_context_block_to_fit(
    prompt_block: str | None,
    max_chars: int,
) -> str | None:
    """
    Remove lowest-priority trailing memory lines at whole-item boundaries until the
    delimited <user_memory_context> block fits within `max_chars` (or returns None).
    """
    if not prompt_block:
        return None
    if len(prompt_block) <= max_chars:
        return prompt_block
    header = f"{MEMORY_CONTEXT_OPEN_TAG}\n"
    footer = f"\n{MEMORY_CONTEXT_CLOSE_TAG}"
    if not prompt_block.startswith(header) or not prompt_block.endswith(footer):
        return None

    inner = prompt_block[len(header) : -len(footer)]
    lines = [line for line in inner.splitlines() if line.startswith("- [")]
    while lines:
        candidate = f"{header}{'\n'.join(lines)}{footer}"
        if len(candidate) <= max_chars:
            return candidate
        lines.pop()
    return None


def _parse_utc_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        return None


def _canonical_token_set(
    text: str,
    entities_json: str = "[]",
    category: str = "",
    *,
    include_phonetics: bool = True,
) -> set[str]:
    tokens: set[str] = set()
    sources = [text]
    if category:
        sources.append(category)
    if entities_json and entities_json != "[]":
        sources.append(entities_json)
    for src in sources:
        for tok in tokenize_unicode_words(src):
            canon = _SPELLING_CANONICAL.get(tok, tok)
            stem = _singularize_ascii_stem(canon)
            tokens.add(tok)
            tokens.add(canon)
            tokens.add(stem)
            for syn in _BILINGUAL_SYNONYMS.get(stem, ()):
                tokens.add(syn)
            if (
                include_phonetics
                and not tok.startswith("phx")
                and tok not in RETRIEVAL_STOPWORDS
                and stem not in RETRIEVAL_STOPWORDS
            ):
                for ph in phonetic_skeletons(tok):
                    tokens.add(ph)
    return tokens


def _normalize_for_phonetic_sim(word: str) -> str:
    w = word.lower().replace("w", "v").replace("ph", "f").replace("ck", "k").replace("x", "ks")
    w = re.sub(r"c([eiy])", r"s\1", w).replace("c", "k")
    w = re.sub(r"tion$", "shan", w)
    w = w.replace("au", "o").replace("ou", "o").replace("oo", "u").replace("ey", "e")
    return w


def _phonetic_match_weight(
    ph_term: str,
    *,
    query_romans: Sequence[str],
    memory_words: Sequence[str],
) -> float:
    """
    Validate a phonetic skeleton match against actual memory tokens to suppress accidental
    consonant-skeleton collisions (e.g. unrelated near-matches or opposite vowel classes).
    """
    if not query_romans:
        return 0.78
    matching_mem = [
        mw
        for mw in memory_words
        if not mw.startswith("phx") and mw.isascii() and ph_term in phonetic_skeletons(mw)
    ]
    if not matching_mem:
        return 0.78

    best_sim = 0.0
    strong_vowel_conflict = False
    for q_rom in query_romans:
        nq = _normalize_for_phonetic_sim(q_rom)
        for m_word in matching_mem:
            nm = _normalize_for_phonetic_sim(m_word)
            ratio = difflib.SequenceMatcher(None, nq, nm).ratio()
            # Penalize clear front-vs-rounded stressed vowel traps (e.g. proton vs protein)
            q_v = [c for c in nq if c in "aeiou"]
            m_v = [c for c in nm if c in "aeiou"]
            clash = (
                len(q_v) >= 2
                and len(m_v) >= 2
                and ((q_v[-1] == "o" and m_v[-1] in "ie") or (q_v[-1] in "ie" and m_v[-1] == "o"))
                and ratio < 0.80
            )
            if ratio > best_sim:
                best_sim = ratio
                strong_vowel_conflict = clash

    if best_sim < 0.48:
        return 0.0
    if strong_vowel_conflict:
        return 0.45
    return 0.85 if best_sim >= 0.75 else 0.72


def _extract_phonetic_query_romans(user_message: str) -> dict[str, list[str]]:
    romans: dict[str, list[str]] = {}
    for tok in tokenize_unicode_words(user_message):
        if any("\u0900" <= c <= "\u097f" for c in tok):
            rom = devanagari_to_roman(tok)
            if not rom:
                continue
            for ph in phonetic_skeletons(tok):
                romans.setdefault(ph, []).append(rom)
    return romans


def _compute_lexical_relevance(
    *,
    primary_terms: Sequence[str],
    context_terms: Sequence[str],
    memory_tokens: set[str],
    phonetic_query_romans: dict[str, list[str]] | None = None,
    raw_memory_words: Sequence[str] | None = None,
) -> tuple[float, int]:
    """Return (weighted_coverage, matched_primary_count) for relevance gating."""
    if not primary_terms and not context_terms:
        return 0.0, 0

    weighted_hits = 0.0
    total_weight = 0.0
    matched_primary = 0

    for term in primary_terms:
        total_weight += 1.0
        syns = _BILINGUAL_SYNONYMS.get(term, ())
        if term.startswith("phx"):
            if term in memory_tokens:
                w = _phonetic_match_weight(
                    term,
                    query_romans=(phonetic_query_romans or {}).get(term, ()),
                    memory_words=raw_memory_words or (),
                )
                if w > 0.0:
                    weighted_hits += w
                    matched_primary += 1
        elif term in memory_tokens:
            weighted_hits += 1.0
            matched_primary += 1
        elif (
            any(syn in memory_tokens for syn in syns)
            or devanagari_roman_variants(term)
            and any(rv in memory_tokens for rv in devanagari_roman_variants(term))
        ):
            weighted_hits += 0.85
            matched_primary += 1
        elif any(ph in memory_tokens for ph in phonetic_skeletons(term)):
            weighted_hits += 0.78
            matched_primary += 1

    for term in context_terms:
        total_weight += 0.55
        syns = _BILINGUAL_SYNONYMS.get(term, ())
        if term in memory_tokens:
            weighted_hits += 0.55
        elif any(syn in memory_tokens for syn in syns):
            weighted_hits += 0.45

    if total_weight <= 0.0:
        return 0.0, 0
    return min(1.0, weighted_hits / total_weight), matched_primary


def _normalize_bm25(raw_bm25: float | None) -> float:
    if raw_bm25 is None:
        return 0.0
    # SQLite FTS5 bm25() returns negative scores (more negative = stronger match).
    # Small corpora (e.g., 2-5 memories on Day 1) can yield near-zero or positive bm25
    # when a term appears in >= 50% of rows; floor matched FTS rows at 0.20 cleanly.
    magnitude = max(0.0, -raw_bm25)
    return max(0.20, magnitude / (magnitude + 2.0))


def _recency_score(updated_at: str, *, now_utc: datetime, half_life_days: float) -> float:
    dt = _parse_utc_datetime(updated_at)
    if dt is None:
        return 0.0
    age_days = max(0.0, (now_utc - dt).total_seconds() / 86400.0)
    return 1.0 / (1.0 + (age_days / max(1.0, half_life_days)))


def _are_conflicting_candidates(a: MemoryRecord, b: MemoryRecord) -> bool:
    """
    Conservative prompt-selection conflict check:
    Triggers ONLY within preference/goal/workflow/alias when two memories target the
    same specific subject (high overlap on meaningful non-filler tokens) rather than
    sharing only a broad category.
    """
    if a.category != b.category or a.category not in _CONFLICT_CATEGORIES:
        return False
    toks_a = {
        _SPELLING_CANONICAL.get(t, t)
        for t in tokenize_unicode_words(f"{a.content} {a.entities_json}")
        if _SPELLING_CANONICAL.get(t, t) not in _GENERIC_SUBJECT_STOPWORDS and len(t) > 2
    }
    toks_b = {
        _SPELLING_CANONICAL.get(t, t)
        for t in tokenize_unicode_words(f"{b.content} {b.entities_json}")
        if _SPELLING_CANONICAL.get(t, t) not in _GENERIC_SUBJECT_STOPWORDS and len(t) > 2
    }
    if not toks_a or not toks_b:
        return False
    shared = toks_a & toks_b
    if len(shared) < 2:
        # Check explicit preference/language pairs sharing a domain anchor like language/reply
        domain_anchors = {"language", "bhasha", "hindi", "english", "hinglish", "format", "tone"}
        has_lang_a = any(k in toks_a for k in ("hindi", "hinglish", "english"))
        has_lang_b = any(k in toks_b for k in ("hindi", "hinglish", "english"))
        return (
            bool(toks_a & domain_anchors)
            and bool(toks_b & domain_anchors)
            and (has_lang_a and has_lang_b)
        )
    overlap_ratio = len(shared) / min(len(toks_a), len(toks_b))
    return overlap_ratio >= 0.40


class MemoryRetriever:
    """
    Privacy-gated contextual memory retriever operating strictly inside backend boundaries.
    """

    def __init__(
        self,
        repository: StorageRepository,
        *,
        incognito_registry: IncognitoSessionRegistry | None = None,
        memory_service: MemoryService | None = None,
        scoring_config: ScoringConfig | None = None,
        retrieval_timeout_seconds: float = DEFAULT_RETRIEVAL_TIMEOUT_SECONDS,
    ) -> None:
        self._repo = repository
        self._incognito = incognito_registry or repository.incognito_registry
        self._memory_service = memory_service
        self._scoring = scoring_config or DEFAULT_SCORING_CONFIG
        self._timeout_seconds = max(0.02, retrieval_timeout_seconds)

    async def _read_authoritative_policy(self) -> MemoryRetentionPolicy:
        if self._memory_service is not None:
            return await self._memory_service.get_retention_policy_strict()
        try:
            raw = await self._repo.get_setting("memory_retention_policy")
        except Exception as exc:
            raise MemoryPolicyUnavailableError() from exc
        if raw is None:
            return MemoryRetentionPolicy()
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict) or not isinstance(parsed.get("memory_enabled"), bool):
                raise ValueError("Policy JSON missing explicit boolean 'memory_enabled'.")
            return MemoryRetentionPolicy.model_validate(parsed)
        except Exception as exc:
            raise MemoryPolicyUnavailableError() from exc

    def _validate_record_safe_for_prompt(
        self,
        record: MemoryRecord,
        *,
        now_utc: datetime,
    ) -> bool:
        if record.status != "active":
            return False
        if record.sensitivity != "normal":
            return False
        if record.expires_at is not None:
            exp_dt = _parse_utc_datetime(record.expires_at)
            if exp_dt is None or exp_dt <= now_utc:
                return False
        if contains_secret_pattern(record.content) is not None:
            logger.warning(
                "Excluded memory %s from prompt injection due to defense-in-depth secret guard",
                record.id,
            )
            return False
        return True

    def _score_candidate(
        self,
        *,
        record: MemoryRecord,
        raw_bm25: float | None,
        from_pinned: bool,
        from_fts: bool,
        primary_terms: Sequence[str],
        context_terms: Sequence[str],
        cfg: ScoringConfig,
        now_utc: datetime,
        phonetic_query_romans: dict[str, list[str]] | None = None,
    ) -> RetrievedMemoryItem | None:
        raw_mem_words = tokenize_unicode_words(f"{record.content} {record.entities_json}")
        mem_tokens = _canonical_token_set(
            f"{record.content} {record.keywords_normalized}",
            record.entities_json,
            record.category,
            include_phonetics="phx" not in record.keywords_normalized,
        )
        bm25_sig = _normalize_bm25(raw_bm25) if from_fts else 0.0
        lex_sig, matched_primary = _compute_lexical_relevance(
            primary_terms=primary_terms,
            context_terms=context_terms,
            memory_tokens=mem_tokens,
            phonetic_query_romans=phonetic_query_romans,
            raw_memory_words=raw_mem_words,
        )

        # Prevent broad-term incidental hits on multi-term unrelated/deleted-target queries.
        # Under strict_lexical_gate=True, min_lexical_relevance applies without mp>=2 bypass.
        if cfg.strict_lexical_gate:
            has_strong_lexical = lex_sig >= cfg.min_lexical_relevance or (
                len(primary_terms) == 0 and lex_sig > 0.0
            )
        else:
            has_strong_lexical = (
                matched_primary >= 2
                or lex_sig >= cfg.min_lexical_relevance
                or (len(primary_terms) == 0 and lex_sig > 0.0)
            )

        # Mandatory relevance gate: even pinned items MUST pass relevance checks (Correction C).
        if cfg.strategy == "bm25":
            if not from_fts:
                return None
            score = bm25_sig
            if score < cfg.min_bm25_only_score:
                return None
            source: MatchSource = "fts5"
        elif cfg.strategy == "bm25_lexical":
            if not has_strong_lexical:
                return None
            if not from_fts and lex_sig < cfg.min_pinned_lexical_relevance:
                return None
            if max(bm25_sig, lex_sig) <= 0.0:
                return None
            score = 0.55 * bm25_sig + 0.45 * lex_sig
            if score < cfg.min_bm25_lexical_score:
                return None
            source = (
                "hybrid" if (from_pinned and from_fts) else ("pinned" if from_pinned else "fts5")
            )
        else:
            # Hybrid multi-signal ranking: relevance-gated recency, confidence, pinned bonus
            if not has_strong_lexical:
                return None
            if not from_fts and lex_sig < cfg.min_pinned_lexical_relevance:
                return None
            base_rel = cfg.bm25_weight * bm25_sig + cfg.lexical_weight * lex_sig
            if base_rel <= 0.0 or (lex_sig == 0.0 and bm25_sig < 0.20):
                return None
            # Extra pinned guard: pinned alone without lexical signal cannot override irrelevance
            if from_pinned and not from_fts and lex_sig < cfg.min_pinned_lexical_relevance:
                return None
            rec_sig = _recency_score(
                record.updated_at,
                now_utc=now_utc,
                half_life_days=cfg.recency_half_life_days,
            )
            conf_sig = max(0.0, min(1.0, float(record.confidence)))
            pin_eligible = record.is_pinned and lex_sig >= cfg.min_pinned_lexical_relevance
            pin_sig = cfg.pinned_bonus if pin_eligible else 0.0
            score = (
                base_rel
                + (cfg.recency_weight * rec_sig)
                + (cfg.confidence_weight * conf_sig)
                + pin_sig
            )
            if score < cfg.min_score_threshold:
                return None
            source = (
                "hybrid" if (from_pinned and from_fts) else ("pinned" if from_pinned else "fts5")
            )

        return RetrievedMemoryItem(
            memory_id=record.id,
            category=record.category,
            content=record.content,
            pinned=record.is_pinned,
            confidence=record.confidence,
            score=round(score, 6),
            match_source=source,
            updated_at=record.updated_at,
        )

    def _select_and_suppress_conflicts(
        self,
        *,
        scored: list[tuple[MemoryRecord, RetrievedMemoryItem]],
        cfg: ScoringConfig,
    ) -> list[RetrievedMemoryItem]:
        # Deterministic ordering: score DESC, updated_at DESC, memory_id ASC
        ordered = sorted(
            scored,
            key=lambda pair: (
                -pair[1].score,
                -(
                    _parse_utc_datetime(pair[1].updated_at) or datetime.min.replace(tzinfo=UTC)
                ).timestamp(),
                pair[1].memory_id,
            ),
        )

        # Conservative conflict suppression among top candidates: newer updated_at wins
        kept_pairs: list[tuple[MemoryRecord, RetrievedMemoryItem]] = []
        for rec, item in ordered:
            replaced = False
            suppressed = False
            for idx, (prev_rec, _prev_item) in enumerate(kept_pairs):
                if _are_conflicting_candidates(rec, prev_rec):
                    dt_new = _parse_utc_datetime(rec.updated_at) or datetime.min.replace(tzinfo=UTC)
                    dt_prev = _parse_utc_datetime(prev_rec.updated_at) or datetime.min.replace(
                        tzinfo=UTC
                    )
                    if dt_new > dt_prev:
                        # Newer conflicting preference supersedes the older one in prompt context
                        kept_pairs[idx] = (rec, item)
                        replaced = True
                    else:
                        suppressed = True
                    break
            if not replaced and not suppressed:
                kept_pairs.append((rec, item))

        # Bound pinned representation so pinned items cannot crowd out topical FTS hits
        final_items: list[RetrievedMemoryItem] = []
        pinned_count = 0
        for _rec, item in kept_pairs:
            if len(final_items) >= cfg.max_items:
                break
            if item.pinned:
                if pinned_count >= cfg.max_pinned_items:
                    continue
                pinned_count += 1
            final_items.append(item)
        return final_items

    async def retrieve(
        self,
        request: RetrievalRequest,
        *,
        scoring_config: ScoringConfig | None = None,
        now_utc: datetime | None = None,
    ) -> RetrievalResult:
        """
        Execute gated, bounded, fail-closed-on-security / fail-open-on-availability retrieval.
        """
        started = time.perf_counter()
        cfg = scoring_config or self._scoring
        effective_now = now_utc or datetime.now(UTC)

        # Gate 1: Authoritative trusted session & Incognito mode/generation snapshot (FAIL CLOSED)
        try:
            if request.session_snapshot is not None:
                snapshot = self._incognito.verify_snapshot(request.session_snapshot)
            else:
                snapshot = self._incognito.capture_session_snapshot(
                    session_id=request.session_id,
                    trusted_context=request.trusted_context,
                    claimed_incognito=request.claimed_incognito,
                )
        except StorageAccessDeniedError as exc:
            raise MemoryAuthorizationError(str(exc), code="SESSION_OR_INCOGNITO_REJECTED") from exc

        # Gate 2: Active Incognito or Incognito snapshot -> 0 policy reads, 0 memory reads
        if snapshot.mode == "incognito" or self._incognito.current_mode == "incognito":
            return RetrievalResult(
                status="incognito",
                prompt_block=None,
                citations=[],
                retrieved_ids=[],
                elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
                session_snapshot=snapshot,
                policy_queries_executed=0,
                candidate_queries_executed=0,
            )

        # Gate 3: Request-level restrict-only override (never enables if global disabled)
        if not request.client_use_memory:
            return RetrievalResult(
                status="disabled",
                prompt_block=None,
                citations=[],
                retrieved_ids=[],
                elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
                session_snapshot=snapshot,
                policy_queries_executed=0,
                candidate_queries_executed=0,
            )

        # Gate 4: Authoritative global memory_enabled policy check (Decision D3 fails closed 503)
        policy_queries = 0
        try:
            policy_queries = 1
            policy = await self._read_authoritative_policy()
        except MemoryPolicyUnavailableError:
            logger.warning("Memory policy unverifiable during retrieval req=%s", request.request_id)
            raise
        except StorageAccessDeniedError as exc:
            raise MemoryAuthorizationError(str(exc), code="SESSION_OR_INCOGNITO_REJECTED") from exc

        if not policy.memory_enabled:
            return RetrievalResult(
                status="disabled",
                prompt_block=None,
                citations=[],
                retrieved_ids=[],
                elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
                session_snapshot=snapshot,
                policy_queries_executed=policy_queries,
                candidate_queries_executed=0,
            )

        # Gate 5: Topic & query normalization (no candidate queries for empty/greeting small talk)
        recent_user_msgs = [t.content for t in request.recent_turns if t.role == "user"]
        primary_terms, context_terms, fts_query_text = extract_retrieval_query_terms(
            request.user_message,
            recent_user_msgs,
            max_fts_terms=16,
        )
        if not primary_terms and not context_terms:
            return RetrievalResult(
                status="empty",
                prompt_block=None,
                citations=[],
                retrieved_ids=[],
                elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
                session_snapshot=snapshot,
                policy_queries_executed=policy_queries,
                candidate_queries_executed=0,
            )

        # Step 6: Bounded SQLite candidate retrieval (fail-open on availability/timeout)
        candidate_queries = 0
        fts_hits: list[tuple[MemoryRecord, float]] = []
        pinned_hits: list[MemoryRecord] = []

        try:
            async with asyncio.timeout(self._timeout_seconds):
                if fts_query_text:
                    candidate_queries += 1
                    fts_hits = await self._repo.search_memories_fts_ranked(
                        fts_query_text,
                        status="active",
                        sensitivity="normal",
                        limit=DEFAULT_MAX_FTS_FETCH,
                        trusted_context=snapshot.trusted_context,
                        claimed_incognito=False,
                    )
                if cfg.strategy != "bm25":
                    candidate_queries += 1
                    pinned_hits = await self._repo.list_pinned_active_memories(
                        sensitivity="normal",
                        limit=DEFAULT_MAX_PINNED_FETCH,
                        trusted_context=snapshot.trusted_context,
                        claimed_incognito=False,
                    )
        except StorageAccessDeniedError as exc:
            raise MemoryAuthorizationError(str(exc), code="SESSION_OR_INCOGNITO_REJECTED") from exc
        except (
            StorageBusyError,
            StorageCancelledError,
            StorageError,
            TimeoutError,
            sqlite3.Error,
        ) as exc:
            logger.warning(
                "Memory retrieval failed open req=%s error_type=%s",
                request.request_id,
                type(exc).__name__,
            )
            return RetrievalResult(
                status="failed_open",
                prompt_block=None,
                citations=[],
                retrieved_ids=[],
                elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
                session_snapshot=snapshot,
                policy_queries_executed=policy_queries,
                candidate_queries_executed=candidate_queries,
            )

        # Step 7: Deduplicate, defense-in-depth sensitivity/expiry/secret filter, and rank
        by_id: dict[str, tuple[MemoryRecord, float | None, bool, bool]] = {}
        for rec, hit_bm25 in fts_hits:
            if not self._validate_record_safe_for_prompt(rec, now_utc=effective_now):
                continue
            by_id[rec.id] = (rec, hit_bm25, rec.is_pinned, True)

        for rec in pinned_hits:
            if not self._validate_record_safe_for_prompt(rec, now_utc=effective_now):
                continue
            if rec.id in by_id:
                existing_rec, existing_bm25, _, from_fts = by_id[rec.id]
                by_id[rec.id] = (existing_rec, existing_bm25, True, from_fts)
            else:
                by_id[rec.id] = (rec, None, True, False)

        phonetic_query_romans = _extract_phonetic_query_romans(request.user_message)
        scored_pairs: list[tuple[MemoryRecord, RetrievedMemoryItem]] = []
        for rec, cand_bm25, from_pinned, from_fts in by_id.values():
            scored = self._score_candidate(
                record=rec,
                raw_bm25=cand_bm25,
                from_pinned=from_pinned,
                from_fts=from_fts,
                primary_terms=primary_terms,
                context_terms=context_terms,
                cfg=cfg,
                now_utc=effective_now,
                phonetic_query_romans=phonetic_query_romans,
            )
            if scored is not None:
                scored_pairs.append((rec, scored))

        selected = self._select_and_suppress_conflicts(scored=scored_pairs, cfg=cfg)
        prompt_block, packed_items = format_memory_context_block(
            selected,
            max_chars=cfg.max_prompt_chars,
        )
        citations = [build_memory_citation(item) for item in packed_items]
        retrieved_ids = [item.memory_id for item in packed_items]

        return RetrievalResult(
            status="ok" if packed_items else "empty",
            prompt_block=prompt_block,
            citations=citations,
            retrieved_ids=retrieved_ids,
            elapsed_ms=round((time.perf_counter() - started) * 1000.0, 3),
            session_snapshot=snapshot,
            policy_queries_executed=policy_queries,
            candidate_queries_executed=candidate_queries,
            items=tuple(packed_items),
        )

    async def record_recall(
        self,
        memory_ids: Sequence[str],
        *,
        snapshot: SessionModeSnapshot,
    ) -> int:
        """
        Safely update last_recalled_at outside the critical retrieval path ONLY if the
        request snapshot remains valid for the current non-Incognito generation.
        """
        if not memory_ids:
            return 0
        self._incognito.assert_snapshot_valid_for_persistence(snapshot)
        if not self._incognito.is_snapshot_policy_current(snapshot):
            return 0
        return await self._repo.touch_last_recalled_at(
            list(memory_ids),
            snapshot=snapshot,
            trusted_context=snapshot.trusted_context,
            claimed_incognito=False,
        )
