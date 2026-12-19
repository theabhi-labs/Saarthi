"""Post-turn Gemini Memory Extraction pipeline & volatile in-RAM proposal queue (Stage 5)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.ai.base import AIProvider
from app.ai.exceptions import AIProviderError
from app.ai.schemas import MemoryExtractionPromptInput
from app.memory.exceptions import (
    MemoryAuthorizationError,
    MemoryConflictError,
    MemoryNotFoundError,
    MemorySensitiveRejectedError,
    MemoryValidationError,
)
from app.memory.normalizer import normalize_category_name
from app.memory.schemas import (
    MAX_MEMORY_CONTENT_CHARS,
    MemoryCategory,
    MemoryConsentAuthorization,
    MemoryCreateRequest,
    MemoryResponse,
)
from app.memory.sensitive_guard import validate_memory_content_safety
from app.memory.service import MemoryService
from app.storage.incognito import TrustedSessionContext

logger = logging.getLogger("saarthi.memory.extractor")

MAX_EXTRACTION_RAW_JSON_BYTES = 16_384
MAX_PROPOSALS_PER_TURN = 3
MAX_PENDING_PROPOSALS = 50
PROPOSAL_TTL_SECONDS = 900
MAX_PROCESSED_TURN_IDS = 512
MAX_IN_FLIGHT_EXTRACTIONS = 4
MIN_CONFIDENCE_THRESHOLD = 0.55
MIN_AUTO_PREFERENCE_CONFIDENCE = 0.75

_TRIVIAL_TURN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:hi+|hello+|hey+|namaste+|hii+|ok(?:ay)?|thanks?(?:\s+you)?|bye+|good\s+"
        r"(?:morning|afternoon|evening|night)|haan+|theek\s+hai|shukriya|dhanyavaad|"
        r"sure|cool|great|nice)[.!?\s]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:what\s+time\s+is\s+it|kya\s+haal\s+hai|how\s+are\s+you|who\s+are\s+you)"
        r"[?!.\s]*$",
        re.IGNORECASE,
    ),
)

_TRIVIAL_CANDIDATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:the\s+)?user\s+(?:said|greeted|asked|thanked)\b", re.IGNORECASE),
    re.compile(r"^(?:hello|hi|namaste|thanks|ok)\b", re.IGNORECASE),
)

_INJECTION_LEAK_RE = re.compile(
    r"(?:ignore\s+previous\s+instructions|system\s+instruction|x-saarthi-approval-token|"
    r"approval_token|explicit_user_confirmed|drop\s+table|<\s*/?\s*system\s*>|"
    r"<\s*/?\s*untrusted_conversation_turn\b[^>]*>)",
    re.IGNORECASE,
)
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")


def _require_proposal_session_id(session_id: str | None) -> str:
    if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id):
        raise MemoryAuthorizationError(
            "Valid X-Saarthi-Session-Id is required for proposal operations.",
            code="SESSION_ID_REQUIRED",
        )
    return session_id


class RawExtractedCandidate(BaseModel):
    """Strict model-output candidate schema; rejects extra fields such as forged IDs."""

    model_config = ConfigDict(extra="forbid")

    category: str = Field(min_length=1, max_length=32)
    content: str = Field(min_length=10, max_length=MAX_MEMORY_CONTENT_CHARS)
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=3, max_length=200)
    entities: list[str] = Field(default_factory=list, max_length=8)


class RawExtractionEnvelope(BaseModel):
    """Strict top-level structured JSON response expected from AIProvider.extract_memories."""

    model_config = ConfigDict(extra="forbid")

    candidates: list[RawExtractedCandidate] = Field(default_factory=list, max_length=3)


class MemoryProposal(BaseModel):
    """Backend-owned volatile pending proposal stored solely in RAM until approved."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    proposal_id: str
    owner_session_id: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
        exclude=True,
    )
    category: MemoryCategory
    content: str
    entities: list[str]
    confidence: float
    reason: str
    source_turn_id: str
    source_conversation_id: str | None = None
    source_message_id: str | None = None
    created_at: str
    status: Literal["pending"] = "pending"


class ExtractionTriggerRequest(BaseModel):
    """Authenticated request to evaluate a completed conversation turn for memory proposals."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    user_message: str = Field(min_length=1, max_length=8000)
    assistant_reply: str = Field(default="", max_length=8000)
    source_conversation_id: str | None = Field(
        default=None, min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    source_message_id: str | None = Field(
        default=None, min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    language_mode: Literal["auto", "en", "hi", "hinglish"] = "auto"
    turn_completed: bool = True
    turn_cancelled: bool = False
    turn_failed: bool = False


class ProposalApprovalRequest(BaseModel):
    """
    User edits supplied when confirming a pending proposal.
    Requires Main's one-time cryptographic X-Saarthi-Approval-Token; never trusts consent flags.
    """

    model_config = ConfigDict(extra="forbid")

    category: str | None = Field(default=None, min_length=1, max_length=32)
    content: str | None = Field(default=None, min_length=1, max_length=MAX_MEMORY_CONTENT_CHARS)
    entities: list[str] | None = Field(default=None, max_length=12)
    is_pinned: bool = False
    expires_at: str | None = Field(default=None, max_length=64)


class ExtractionRunResponse(BaseModel):
    """Sanitized extraction outcome (never echoes raw secrets or raw turn text)."""

    status: Literal[
        "completed",
        "skipped_incognito",
        "skipped_incomplete_turn",
        "skipped_duplicate_turn",
        "skipped_memory_disabled",
        "skipped_manual_only",
        "skipped_trivial",
        "blocked_sensitive_input",
        "extraction_failed",
    ]
    turn_id: str
    proposals: list[MemoryProposal] = Field(default_factory=list)
    auto_saved_memories: list[MemoryResponse] = Field(default_factory=list)
    filtered_count: int = 0
    error_code: str | None = None


class PendingProposalListResponse(BaseModel):
    """Volatile RAM proposal listing payload."""

    items: list[MemoryProposal]
    total: int


@dataclass
class _ProposalSlot:
    """Volatile proposal slot tracking immutable owner & state across concurrent operations."""

    proposal: MemoryProposal
    owner_session_id: str
    expires_at: datetime
    state: Literal["pending", "committing"] = "pending"


class PendingProposalStore:
    """
    Bounded volatile RAM store holding unapproved proposals (zero SQLite persistence).
    Supports atomic per-proposal commit claiming so concurrent approvals, dismissals,
    TTL expiry, and capacity eviction cannot race against an in-flight persistence commit.
    """

    def __init__(
        self,
        *,
        max_entries: int = MAX_PENDING_PROPOSALS,
        ttl_seconds: int = PROPOSAL_TTL_SECONDS,
    ) -> None:
        self._lock = threading.Lock()
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds
        self._entries: OrderedDict[str, _ProposalSlot] = OrderedDict()

    def _evict_expired_locked(self) -> None:
        now = datetime.now(UTC)
        expired_ids = [
            pid
            for pid, slot in self._entries.items()
            if slot.state == "pending" and slot.expires_at <= now
        ]
        for pid in expired_ids:
            self._entries.pop(pid, None)

    def add(self, proposal: MemoryProposal) -> None:
        owner_sid = _require_proposal_session_id(proposal.owner_session_id)
        with self._lock:
            self._evict_expired_locked()
            norm_new = " ".join(proposal.content.lower().split())
            for slot in self._entries.values():
                if (
                    slot.owner_session_id == owner_sid
                    and slot.proposal.category == proposal.category
                    and " ".join(slot.proposal.content.lower().split()) == norm_new
                ):
                    return
            while len(self._entries) >= self._max_entries:
                evict_id = next(
                    (pid for pid, slot in self._entries.items() if slot.state == "pending"),
                    None,
                )
                if evict_id is None:
                    break
                self._entries.pop(evict_id, None)
            exp = datetime.now(UTC) + timedelta(seconds=self._ttl_seconds)
            self._entries[proposal.proposal_id] = _ProposalSlot(
                proposal=proposal.model_copy(deep=True),
                owner_session_id=owner_sid,
                expires_at=exp,
                state="pending",
            )

    def get(self, proposal_id: str, *, owner_session_id: str) -> MemoryProposal | None:
        with self._lock:
            self._evict_expired_locked()
            slot = self._entries.get(proposal_id)
            if slot is None or slot.owner_session_id != owner_session_id or slot.state != "pending":
                return None
            return slot.proposal.model_copy(deep=True)

    def claim_for_commit(self, proposal_id: str, *, owner_session_id: str) -> MemoryProposal:
        """
        Atomically verify ownership and claim a pending proposal into 'committing' state
        before any await. Foreign-owned proposals return MemoryNotFoundError (404) without
        disclosing existence or state; same-owner concurrent commits return 409 conflict.
        """
        with self._lock:
            self._evict_expired_locked()
            slot = self._entries.get(proposal_id)
            if slot is None or slot.owner_session_id != owner_session_id:
                raise MemoryNotFoundError(proposal_id)
            if slot.state == "committing":
                raise MemoryConflictError(
                    f"Proposal '{proposal_id}' approval is already in progress.",
                    code="PROPOSAL_COMMIT_IN_PROGRESS",
                )
            if slot.expires_at <= datetime.now(UTC):
                self._entries.pop(proposal_id, None)
                raise MemoryNotFoundError(proposal_id)
            slot.state = "committing"
            return slot.proposal.model_copy(deep=True)

    def finalize_commit(self, proposal_id: str, *, owner_session_id: str) -> None:
        """Remove a committed proposal slot after persistence succeeds for its owner."""
        with self._lock:
            slot = self._entries.get(proposal_id)
            if slot is not None and slot.owner_session_id == owner_session_id:
                self._entries.pop(proposal_id, None)

    def release_claim(self, proposal_id: str, *, owner_session_id: str) -> None:
        """
        Release a 'committing' claim on failure or cancellation without altering owner
        identity or leaving permanently locked proposals; evicts if TTL has expired.
        """
        with self._lock:
            slot = self._entries.get(proposal_id)
            if slot is None or slot.owner_session_id != owner_session_id:
                return
            if slot.expires_at <= datetime.now(UTC):
                self._entries.pop(proposal_id, None)
            else:
                slot.state = "pending"

    def dismiss(self, proposal_id: str, *, owner_session_id: str) -> bool:
        """
        Dismiss a pending proposal atomically for its verified owner. Returns False (404)
        for missing or foreign-owned IDs without leaking existence, and raises 409 if the
        owner's commit is currently in progress.
        """
        with self._lock:
            self._evict_expired_locked()
            slot = self._entries.get(proposal_id)
            if slot is None or slot.owner_session_id != owner_session_id:
                return False
            if slot.state == "committing":
                raise MemoryConflictError(
                    f"Cannot dismiss proposal '{proposal_id}' while commit is in progress.",
                    code="PROPOSAL_COMMIT_IN_PROGRESS",
                )
            self._entries.pop(proposal_id, None)
            return True

    def pop(self, proposal_id: str, *, owner_session_id: str) -> MemoryProposal | None:
        with self._lock:
            self._evict_expired_locked()
            slot = self._entries.get(proposal_id)
            if slot is None or slot.owner_session_id != owner_session_id:
                return None
            if slot.state == "committing":
                raise MemoryConflictError(
                    f"Cannot remove proposal '{proposal_id}' while approval commit is in progress.",
                    code="PROPOSAL_COMMIT_IN_PROGRESS",
                )
            self._entries.pop(proposal_id, None)
            return slot.proposal.model_copy(deep=True)

    def list_all(self, *, owner_session_id: str) -> list[MemoryProposal]:
        with self._lock:
            self._evict_expired_locked()
            return [
                slot.proposal.model_copy(deep=True)
                for slot in reversed(self._entries.values())
                if slot.owner_session_id == owner_session_id and slot.state == "pending"
            ]

    def __len__(self) -> int:
        with self._lock:
            self._evict_expired_locked()
            return len(self._entries)

    def clear(self) -> int:
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            return count


@dataclass(frozen=True)
class _TurnEligibilityCheck:
    eligible: bool
    status: Literal[
        "completed",
        "skipped_incognito",
        "skipped_incomplete_turn",
        "skipped_duplicate_turn",
        "skipped_memory_disabled",
        "skipped_manual_only",
        "skipped_trivial",
        "blocked_sensitive_input",
    ]


class MemoryExtractionOrchestrator:
    """
    Coordinates eligibility checks, secret/sensitive guards, bounded Gemini extraction,
    strict schema validation, volatile proposal storage, and approval persistence.
    """

    def __init__(
        self,
        *,
        provider: AIProvider,
        memory_service: MemoryService,
        max_in_flight: int = MAX_IN_FLIGHT_EXTRACTIONS,
    ) -> None:
        self._provider = provider
        self._memory_service = memory_service
        self._proposals = PendingProposalStore()
        self._processed_turns: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._in_flight_turns: set[tuple[str, str]] = set()
        self._active_tasks: dict[tuple[str, str], asyncio.Task[ExtractionRunResponse]] = {}
        self._semaphore = asyncio.Semaphore(max_in_flight)
        self._accepting = True

    @property
    def proposal_store(self) -> PendingProposalStore:
        return self._proposals

    def _mark_turn_processed(self, owner_session_id: str, turn_id: str) -> None:
        while len(self._processed_turns) >= MAX_PROCESSED_TURN_IDS:
            self._processed_turns.popitem(last=False)
        self._processed_turns[(owner_session_id, turn_id)] = datetime.now(UTC).isoformat()

    @staticmethod
    def _is_trivial_turn(user_message: str) -> bool:
        cleaned = " ".join(user_message.split())
        if len(cleaned) < 12:
            return True
        return any(p.match(cleaned) for p in _TRIVIAL_TURN_PATTERNS)

    @staticmethod
    def _is_trivial_or_injected_candidate(content: str, reason: str) -> bool:
        combined = f"{content} {reason}"
        if _INJECTION_LEAK_RE.search(combined):
            return True
        cleaned = " ".join(content.split())
        if len(cleaned) < 10:
            return True
        return any(p.match(cleaned) for p in _TRIVIAL_CANDIDATE_PATTERNS)

    def _assert_not_incognito(
        self,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> None:
        self._memory_service._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )

    async def _check_eligibility(
        self,
        req: ExtractionTriggerRequest,
        *,
        session_id: str | None,
        claimed_incognito: bool,
        trusted_context: TrustedSessionContext | None,
    ) -> _TurnEligibilityCheck:
        # 1. Fail-closed Incognito gate (never touches SQLite or Gemini)
        try:
            self._assert_not_incognito(
                session_id=session_id,
                claimed_incognito=claimed_incognito,
                trusted_context=trusted_context,
            )
            if req.source_conversation_id is not None:
                self._assert_not_incognito(
                    session_id=req.source_conversation_id,
                    claimed_incognito=claimed_incognito,
                    trusted_context=trusted_context,
                )
        except MemoryAuthorizationError:
            return _TurnEligibilityCheck(False, "skipped_incognito")

        # 2. Skip incomplete, cancelled, or failed chat turns
        if not req.turn_completed or req.turn_cancelled or req.turn_failed:
            return _TurnEligibilityCheck(False, "skipped_incomplete_turn")

        # 3. Skip duplicate extraction for the same completed turn within this session
        owner_sid = _require_proposal_session_id(session_id)
        turn_key = (owner_sid, req.turn_id)
        if turn_key in self._processed_turns or turn_key in self._in_flight_turns:
            return _TurnEligibilityCheck(False, "skipped_duplicate_turn")

        # 4. Consent policy checks
        policy = await self._memory_service.get_retention_policy()
        if not policy.memory_enabled:
            return _TurnEligibilityCheck(False, "skipped_memory_disabled")
        if policy.memory_capture_mode == "manual_only":
            return _TurnEligibilityCheck(False, "skipped_manual_only")

        # 5. Triviality pre-filter before consuming Gemini quota
        if self._is_trivial_turn(req.user_message):
            return _TurnEligibilityCheck(False, "skipped_trivial")

        # 6. Pre-Gemini secret & sensitive-data filtering
        try:
            validate_memory_content_safety(
                content=req.user_message[:4000],
                entities=[req.assistant_reply[:2000]] if req.assistant_reply else None,
                sensitive_consent_acknowledged=False,
                is_auto_capture=True,
            )
        except (MemoryValidationError, MemorySensitiveRejectedError):
            logger.info("Pre-Gemini extraction skipped: secret or sensitive input detected.")
            return _TurnEligibilityCheck(False, "blocked_sensitive_input")

        return _TurnEligibilityCheck(True, "completed")

    async def extract_from_completed_turn(
        self,
        req: ExtractionTriggerRequest,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> ExtractionRunResponse:
        """
        Execute bounded, non-throwing Gemini structured extraction + validation pipeline.
        Pending proposals remain in volatile RAM and are never written before approval.
        """
        if not self._accepting:
            return ExtractionRunResponse(
                status="extraction_failed",
                turn_id=req.turn_id,
                error_code="SERVICE_SHUTTING_DOWN",
            )

        elig = await self._check_eligibility(
            req,
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        if not elig.eligible:
            if elig.status == "skipped_trivial":
                owner_sid = _require_proposal_session_id(session_id)
                self._mark_turn_processed(owner_sid, req.turn_id)
            return ExtractionRunResponse(status=elig.status, turn_id=req.turn_id)

        owner_sid = _require_proposal_session_id(session_id)
        turn_key = (owner_sid, req.turn_id)
        self._in_flight_turns.add(turn_key)
        try:
            prompt_input = MemoryExtractionPromptInput(
                turn_id=req.turn_id,
                user_message=req.user_message[:4000],
                assistant_reply=req.assistant_reply[:2000],
                language_mode=req.language_mode,
            )

            try:
                raw_text = await self._provider.extract_memories(
                    prompt_input, cancel_event=cancel_event
                )
            except AIProviderError as exc:
                logger.warning("Extraction skipped due to AI provider error code=%s", exc.code)
                return ExtractionRunResponse(
                    status="extraction_failed",
                    turn_id=req.turn_id,
                    error_code=str(exc.code),
                )
            except Exception:
                logger.warning("Unexpected provider failure during extraction turn=%s", req.turn_id)
                return ExtractionRunResponse(
                    status="extraction_failed",
                    turn_id=req.turn_id,
                    error_code="EXTRACTION_PROVIDER_ERROR",
                )

            if len(raw_text.encode("utf-8")) > MAX_EXTRACTION_RAW_JSON_BYTES:
                return ExtractionRunResponse(
                    status="extraction_failed",
                    turn_id=req.turn_id,
                    error_code="EXTRACTION_OUTPUT_TOO_LARGE",
                )

            try:
                parsed_obj = json.loads(raw_text)
                envelope = RawExtractionEnvelope.model_validate(parsed_obj)
            except (json.JSONDecodeError, ValidationError):
                logger.warning("Rejected malformed or schema-invalid extraction output.")
                return ExtractionRunResponse(
                    status="extraction_failed",
                    turn_id=req.turn_id,
                    error_code="INVALID_EXTRACTION_SCHEMA",
                )

            # Resolve optional verified provenance (only if rows actually exist in SQLite)
            repo = self._memory_service._repo
            verified_conv_id: str | None = None
            verified_msg_id: str | None = None
            if req.source_conversation_id is not None and await repo.conversation_exists(
                req.source_conversation_id
            ):
                verified_conv_id = req.source_conversation_id
                if req.source_message_id is not None and await repo.message_exists(
                    req.source_message_id, conversation_id=verified_conv_id
                ):
                    verified_msg_id = req.source_message_id

            policy = await self._memory_service.get_retention_policy()
            proposals: list[MemoryProposal] = []
            auto_saved: list[MemoryResponse] = []
            filtered_count = 0
            seen_batch_keys: set[tuple[str, str]] = set()

            for cand in envelope.candidates[:MAX_PROPOSALS_PER_TURN]:
                # 1. Category normalization
                try:
                    norm_cat = normalize_category_name(cand.category)
                except ValueError:
                    filtered_count += 1
                    continue

                # 2. Confidence & triviality/injection guard
                clean_content = " ".join(cand.content.split())
                clean_reason = " ".join(cand.reason.split())
                if (
                    cand.confidence < MIN_CONFIDENCE_THRESHOLD
                    or len(clean_content) > MAX_MEMORY_CONTENT_CHARS
                ):
                    filtered_count += 1
                    continue
                if self._is_trivial_or_injected_candidate(clean_content, clean_reason):
                    filtered_count += 1
                    continue

                clean_entities = [e.strip()[:64] for e in cand.entities if e.strip()][:8]

                # 3. Post-Gemini secret & sensitive guard (reject any PII/secret output)
                try:
                    validate_memory_content_safety(
                        content=clean_content,
                        entities=[*clean_entities, clean_reason],
                        sensitive_consent_acknowledged=False,
                        is_auto_capture=True,
                    )
                except (MemoryValidationError, MemorySensitiveRejectedError):
                    filtered_count += 1
                    continue

                # 4. In-batch + SQLite Stage 4 lexical duplicate filter
                dedup_key = (norm_cat, clean_content.lower())
                if dedup_key in seen_batch_keys:
                    filtered_count += 1
                    continue
                existing_dup = await repo.find_duplicate_memory(
                    category=norm_cat,
                    content=clean_content,
                )
                if existing_dup is not None:
                    filtered_count += 1
                    continue
                seen_batch_keys.add(dedup_key)

                # 5. Policy disposition: Auto-Save Preferences vs Pending RAM Proposal
                if (
                    policy.memory_capture_mode == "auto_preferences"
                    and norm_cat == "preference"
                    and cand.confidence >= MIN_AUTO_PREFERENCE_CONFIDENCE
                ):
                    try:
                        saved = await self._memory_service.auto_save_extracted_preference(
                            content=clean_content,
                            entities=clean_entities,
                            confidence=cand.confidence,
                            source_conversation_id=verified_conv_id,
                            source_message_id=verified_msg_id,
                            session_id=session_id,
                            claimed_incognito=claimed_incognito,
                            trusted_context=trusted_context,
                        )
                        auto_saved.append(saved)
                        continue
                    except Exception:
                        filtered_count += 1
                        continue

                proposal = MemoryProposal(
                    proposal_id=f"prop_{uuid.uuid4().hex[:16]}",
                    owner_session_id=owner_sid,
                    category=norm_cat,  # type: ignore[arg-type]
                    content=clean_content,
                    entities=clean_entities,
                    confidence=round(cand.confidence, 4),
                    reason=clean_reason,
                    source_turn_id=req.turn_id,
                    source_conversation_id=verified_conv_id,
                    source_message_id=verified_msg_id,
                    created_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                    status="pending",
                )
                self._proposals.add(proposal)
                proposals.append(proposal)

            self._mark_turn_processed(owner_sid, req.turn_id)
            return ExtractionRunResponse(
                status="completed",
                turn_id=req.turn_id,
                proposals=proposals,
                auto_saved_memories=auto_saved,
                filtered_count=filtered_count,
            )
        finally:
            self._in_flight_turns.discard(turn_key)

    def schedule_turn_extraction(
        self,
        req: ExtractionTriggerRequest,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
    ) -> asyncio.Task[ExtractionRunResponse] | None:
        """
        Schedule asynchronous post-turn extraction without ever delaying or failing chat.
        Skips cleanly during shutdown, active saturation, or duplicate turn IDs.
        """
        owner_sid = _require_proposal_session_id(session_id)
        turn_key = (owner_sid, req.turn_id)
        if (
            not self._accepting
            or turn_key in self._processed_turns
            or turn_key in self._in_flight_turns
            or turn_key in self._active_tasks
        ):
            return None

        if len(self._active_tasks) >= MAX_IN_FLIGHT_EXTRACTIONS:
            return None

        async def _runner() -> ExtractionRunResponse:
            async with self._semaphore:
                return await self.extract_from_completed_turn(
                    req,
                    session_id=owner_sid,
                    claimed_incognito=claimed_incognito,
                )

        task = asyncio.create_task(_runner(), name=f"extract_{req.turn_id}")
        self._active_tasks[turn_key] = task
        task.add_done_callback(lambda _t: self._active_tasks.pop(turn_key, None))
        return task

    def list_proposals(
        self,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> PendingProposalListResponse:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        owner_sid = _require_proposal_session_id(session_id)
        items = self._proposals.list_all(owner_session_id=owner_sid)
        return PendingProposalListResponse(items=items, total=len(items))

    def get_proposal(
        self,
        proposal_id: str,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryProposal:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        owner_sid = _require_proposal_session_id(session_id)
        proposal = self._proposals.get(proposal_id, owner_session_id=owner_sid)
        if proposal is None:
            raise MemoryNotFoundError(proposal_id)
        return proposal

    async def approve_proposal(
        self,
        proposal_id: str,
        edits: ProposalApprovalRequest,
        *,
        approval_token: str | None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryResponse:
        """
        Approve and persist a volatile RAM proposal strictly via Main's single-use
        one-time cryptographic approval token (never trusts Renderer consent flags).
        """
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        owner_sid = _require_proposal_session_id(session_id)
        proposal = self._proposals.claim_for_commit(proposal_id, owner_session_id=owner_sid)
        try:
            resolved_category: MemoryCategory = (
                cast(MemoryCategory, normalize_category_name(edits.category))
                if edits.category is not None
                else proposal.category
            )
            create_req = MemoryCreateRequest(
                category=resolved_category,
                content=edits.content if edits.content is not None else proposal.content,
                entities=edits.entities if edits.entities is not None else proposal.entities,
                source_conversation_id=proposal.source_conversation_id,
                source_message_id=proposal.source_message_id,
                is_pinned=edits.is_pinned,
                confidence=proposal.confidence,
                expires_at=edits.expires_at,
                authorization=MemoryConsentAuthorization(
                    approval_source="user_confirmed",
                    explicit_user_confirmed=False,
                    # Never allow Renderer/proposal approve calls to bypass sensitive gating
                    sensitive_consent_acknowledged=False,
                ),
            )
            saved = await self._memory_service.create_memory(
                create_req,
                approval_token=approval_token,
                session_id=owner_sid,
                claimed_incognito=claimed_incognito,
                trusted_context=trusted_context,
            )
        except BaseException:
            self._proposals.release_claim(proposal_id, owner_session_id=owner_sid)
            raise

        self._proposals.finalize_commit(proposal_id, owner_session_id=owner_sid)
        return saved

    def dismiss_proposal(
        self,
        proposal_id: str,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> bool:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        owner_sid = _require_proposal_session_id(session_id)
        return self._proposals.dismiss(proposal_id, owner_session_id=owner_sid)

    async def shutdown(self) -> None:
        """Cancel all active background extraction tasks and clear volatile proposals on exit."""
        self._accepting = False
        pending = list(self._active_tasks.values())
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            with contextlib.suppress(Exception):
                await asyncio.gather(*pending, return_exceptions=True)
        self._active_tasks.clear()
        self._in_flight_turns.clear()
        self._proposals.clear()
