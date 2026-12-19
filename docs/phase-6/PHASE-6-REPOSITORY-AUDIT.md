# Saarthi — Phase 6 Stage 1: Repository Audit & Architecture Discovery

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-AUDIT` |
| **Phase / Stage** | Phase 6 — Memory & Personalization Engine (Stage 1 Audit Only) |
| **Date** | 2026-12-16 |
| **Verified Baseline** | Commit `250dd49` (local post-Phase-5 docs exit `0` via `.\scripts\validate.ps1`) |

---

## 1. Executive Audit Summary

Phase 1–5 delivered the Electron + React + TypeScript desktop shell, Main-supervised FastAPI sidecar, Gemini SSE streaming chat (`google-genai` behind `AIProvider`), and Push-to-Talk voice (`GeminiSTTProvider` + `WindowsOneCoreTTSProvider`).

Currently, **zero persistent conversation or memory storage exists in application code**:
- All conversations and messages reside ephemerally in Renderer RAM (`useChatStore.ts`) and vanish when Electron exits.
- Only non-sensitive UI/voice preferences persist on disk via `PreferencesStore` (`apps/desktop/src/main/preferences.ts` writing `ui-preferences.json` inside `app.getPath('userData')`).
- Phase 1 blueprint (`DOC-06`, `DOC-10`, `ADR-004`) already designed a single local **SQLite 3 WAL + FTS5** database architecture (`sqlite3` in Python 3.12.4 confirmed compiled with **SQLite `3.45.3` and `FTS5` enabled**).
- Note on roadmap numbering: Phase 1 `13-COMPLETE-12-PHASE-ROADMAP.md` placed Voice in Phase 4 and Memory in Phase 5; actual execution delivered UI in Phase 3, AI Brain in Phase 4, and Voice in Phase 5, making **Phase 6** the Memory & Personalization Engine phase.

---

## 2. Actual Files Inspected

### Phase 1–5 Architecture & Blueprint Documents
- `docs/03-FUNCTIONAL-AND-NONFUNCTIONAL-REQUIREMENTS.md` (`FR-001`–`FR-054`, `NFR-001`–`NFR-042`)
- `docs/06-DATABASE-DESIGN.md` (`SQLite 3 WAL`, `conversations`, `messages`, `memory_items`, `memory_fts`, `user_settings`, triggers, audit limitations)
- `docs/07-API-AND-COMMUNICATION-CONTRACTS.md` (Zero-trust Renderer boundary, `conversations`, `memories`, SSE `memory_proposed` / `citation`, `incognito-sessions`, `privacy/wipe-all`)
- `docs/08-SECURITY-AND-PRIVACY.md` (`THR-01`–`THR-10`, `SEC-01`–`SEC-11`, prompt-injection defense-in-depth, Windows DPAPI limitations)
- `docs/10-VOICE-AND-MEMORY-DESIGN.md` (Memory taxonomy, Hinglish normalization, capture policies, Phase 8 vector evaluation gate)
- `docs/13-COMPLETE-12-PHASE-ROADMAP.md` & `docs/14-RISK-REGISTER-AND-OPEN-QUESTIONS.md` (`OQ-01`–`OQ-04`)
- `docs/adr/ADR-002-backend-architecture.md` & `docs/adr/ADR-004-memory-strategy.md`

### Backend Source Files (`apps/backend`)
- `apps/backend/pyproject.toml` & `apps/backend/requirements.lock`
- `apps/backend/app/main.py` (`create_app`, sidecar state & router wiring)
- `apps/backend/app/core/config.py` (`AppSettings`, `_discover_env_files`) & `apps/backend/app/core/security.py` (`verify_loopback_host`, `verify_bearer_auth`)
- `apps/backend/app/api/chat.py` (`/api/v1/ai/status`, `/chat`, `/chat/stream`, `/{id}/cancel`)
- `apps/backend/app/ai/base.py` (`AIProvider`), `apps/backend/app/ai/schemas.py` (`ChatGenerationRequest`, `ConversationTurnMessage`)
- `apps/backend/app/ai/context_policy.py` (`build_bounded_context`), `apps/backend/app/ai/system_prompt.py` (`SAARTHI_SYSTEM_INSTRUCTION`)
- `apps/backend/app/ai/gemini/provider.py` (`GeminiProvider`), `apps/backend/app/ai/gemini/models.py` (`build_generate_config`, `to_gemini_contents`)

### Desktop & Infrastructure Source Files (`apps/desktop`, `.github`, `tests`)
- `apps/desktop/src/main/index.ts`, `ipc.ts`, `sidecar.ts`, `preferences.ts`, `chatBridge.ts`, `security.ts`
- `apps/desktop/src/preload/index.ts` & `apps/desktop/src/shared/contracts.ts`
- `apps/desktop/src/renderer/App.tsx`, `services/desktopBridge.ts`, `services/chatService.ts`, `stores/useAppStore.ts`, `stores/useChatStore.ts`
- `.github/workflows/ci.yml` & `tests/infrastructure/validate_repo.py`

---

## 3. Existing Architecture & Data Flow Findings

1. **Trusted Communication Topology (Preserve Unchanged):**
   `React Renderer (sandbox: true, contextIsolation: true)` -> `Typed Preload Bridge (window.saarthiDesktop)` -> `Electron Main (origin + payload validation, holds 256-bit Bearer token)` -> `FastAPI Sidecar (127.0.0.1:0, hmac.compare_digest, Host header check)`.
   Renderer has zero direct SQLite, filesystem, or HTTP localhost access.

2. **Current Chat Data Flow (`useChatStore` -> `BackendSaarthiChatService` -> `MainChatBridge` -> `/api/v1/chat/stream`):**
   - `useChatStore` sends `{ requestId, message, history: ConversationTurnMessage[] }` transiently from RAM.
   - `apps/backend/app/ai/schemas.py` validates `ChatGenerationRequest(extra="forbid")` with NO `conversation_id`, NO `incognito` flag, and NO retrieved memory context field.
   - `GeminiProvider.stream()` calls `build_bounded_context()` (history sliding window only) and `build_generate_config()`, which injects static `SAARTHI_SYSTEM_INSTRUCTION` (currently stating Saarthi has no long-term memory).
   - No `memory_proposed` SSE event, no `citation` SSE event, and no conversation CRUD endpoints exist yet.

3. **Sidecar Data Directory Gap (`apps/desktop/src/main/sidecar.ts`):**
   - `SidecarSupervisor.spawnAndWaitForReady()` injects `SAARTHI_AUTH_TOKEN`, `SAARTHI_BACKEND_PORT=0`, `PYTHONUNBUFFERED=1`, and removes `ELECTRON_RUN_AS_NODE`.
   - **Gap:** `SidecarSupervisor` does NOT pass Electron's `app.getPath('userData')` (`SAARTHI_DATA_DIR`) to Python yet. FastAPI currently has no sidecar-managed data path setting in `AppSettings`.

4. **UI Placeholders Already Provisioned (`apps/desktop/src/renderer/App.tsx`):**
   - Sidebar sections `'conversations'` ("Conversations Archive") and `'memory'` ("Long-Term Memory Inspector") render `ModuleComingSoonView` placeholders referencing local SQLite WAL, Hinglish normalization, Ask-Before-Saving, and JSON/MD export + 1-click wipe.
   - Note minor naming drift: `App.tsx:317` mentions `jarvis.db / Saarthi store`; Phase 6 implementation should use Saarthi branding (`saarthi.db` under `%LOCALAPPDATA%\Saarthi\data\` or `userData`) while maintaining schema design equivalence with `DOC-06`.

5. **Database & Dependency Readiness:**
   - Python 3.12.4 stdlib `sqlite3` verified natively linked with **SQLite `3.45.3`** and **`FTS5` enabled** (`CREATE VIRTUAL TABLE ... USING fts5` succeeds cleanly in `:memory:` without extra native wheels).
   - `apps/backend/pyproject.toml` has no SQLite async/migration package yet; `docs/DEPENDENCY-REGISTER.md` lists `aiosqlite` as deferred (`>=` Phase 5+ / Phase 6).

---

## 4. Reusable Components vs Security/Architectural Gaps

| Area | Existing Reusable Assets | Identified Gaps for Phase 6 |
| :--- | :--- | :--- |
| **Backend Auth & Lifecycle** | `verify_loopback_host`, `verify_bearer_auth`, `SidecarSupervisor` graceful shutdown & `/api/v1/system/shutdown` | Add DB connection close / `PRAGMA wal_checkpoint(TRUNCATE)` on shutdown; inject `SAARTHI_DATA_DIR` from Electron Main cleanly |
| **AI Provider Abstraction** | `AIProvider` (`base.py`), `GeminiProvider`, `MockAIProvider`, `build_bounded_context` | Support bounded memory context injection safely separated from system instructions; structured post-turn extraction behind provider interface |
| **Preload & Main IPC Gate** | Typed `IPC_CHANNELS`, `assertTrustedSender`, `MainChatBridge` SSE/cancel pattern, `PreferencesStore` atomic JSON | Add scoped `conversations.*`, `memories.*`, `privacy.*` IPC channels, payload validators in `main/security.ts`, and Main Save Dialog for JSON/MD export |
| **Prompt Injection Defense** | Backend-enforced `SAARTHI_SYSTEM_INSTRUCTION`, Pydantic `extra='forbid'`, secret exclusion (`scrubSensitiveOutput`) | Retrieved memories must be treated as **untrusted user/data records** wrapped cleanly, never trusted as tool/system instructions; extraction filter must block secrets (`AIza*`, `Bearer`, passwords) |
| **Encryption & Threat Model** | Windows DPAPI `OQ-01` posture documented in `DOC-08` | SQLite plain files in `%LOCALAPPDATA%` are readable by same-user malware (`THR-11`/`RSK-11`); clarify whether plain SQLite WAL suffices initially or SQLCipher is deferred |

---

## 5. Baseline Validation Results (Observed Pre-Stage-1)

Latest full repository run (`.\scripts\validate.ps1` after Phase 5 audit doc edits):
- **Frontend ESLint & Prettier:** `0` errors / formatted cleanly
- **TypeScript (`tsc --noEmit` across `main`, `preload`, `renderer`, `tests`):** `0` errors
- **Desktop Vitest (`8` files):** **`46 / 46` passed** (including `SidecarSupervisor`, `MainChatBridge`, `MainVoiceBridge`, and Phase 5 E2E)
- **Desktop Build & `npm audit --audit-level=high`:** Built cleanly, `0` vulnerabilities
- **Backend Ruff & MyPy (`43` files strict):** `0` errors
- **Backend Pytest (`5` files):** **`33 / 33` passed** (0 skipped)
- **Backend Licenses (`pip-licenses`):** `51` packages checked, `0` AGPL
- **Repo Hygiene (`validate_repo.py`):** Passed (zero leaked secrets, Preload checks intact)
- **Remote GitHub Actions CI (`49745347788` on `250dd49`):** **`completed / success`** across both `Desktop (Windows)` and `Backend & Repo Hygiene (Windows)`.
