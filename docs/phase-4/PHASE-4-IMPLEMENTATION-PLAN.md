# Phase 4 Implementation Plan: Saarthi AI Brain & Secure Gemini Connectivity

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `PHASE-4-IMPLEMENTATION-PLAN` |
| **Date** | 2026-12-16 |
| **Product Identity** | **Saarthi** — Your Personal AI Operating Assistant |
| **Status** | Pre-Implementation Plan |

---

## 1. Existing Architecture Assessment

- **Electron Shell (`apps/desktop`):** Phase 3 implemented `BrowserWindow` zero-trust defaults (`contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, `webSecurity: true`), strict origin-checked IPC (`src/main/ipc.ts`), non-secret `PreferencesStore`, and a clean `ChatAssistantService` abstraction (`MockSaarthiChatService`) inside React/Zustand.
- **Python Backend (`apps/backend`):** Phase 2 implemented a minimal FastAPI bootstrap (`GET /api/v1/health`) with strict `ruff`, `mypy`, and `pytest` tooling.
- **Deferred Items Now Addressed in Phase 4:**
  - Electron Main-managed Python sidecar lifecycle (spawning, ephemeral loopback port, 256-bit per-launch bearer token, bounded restarts, orphan-free cleanup).
  - Constant-time bearer token authentication middleware on FastAPI.
  - `AIProvider` abstraction (`ADR-003`) + official `google-genai` SDK integration + genuine SSE streaming through Main ↔ Preload ↔ Renderer.

---

## 2. Current Security Gaps & Unresolved Phase 1 Decisions

1. **Unauthenticated Backend & Unsupervised Sidecar:** `apps/backend` currently has no bearer token middleware (`NFR-011`) and Electron Main only probes a manually started port (`8765`). Phase 4 implements Main-managed spawning, random 256-bit token injection via process environment, and `hmac.compare_digest` verification.
2. **Credential Model (`OQ-01` Pending Owner Approval):** `OQ-01` (BYOK vs. Managed Subscription vs. Hybrid) remains pending (`docs/14-RISK-REGISTER-AND-OPEN-QUESTIONS.md`). Therefore, Phase 4:
   - Supports local development credentials via an ignored `.env` file / runtime environment injection into the Python sidecar only.
   - Does **not** add user-facing API key input screens or subscription/billing flows to the UI.
   - Keeps `OQ-02`, `OQ-03`, and `OQ-04` explicitly open.
3. **Windows DPAPI Threat Honesty:** As documented in `08-SECURITY-AND-PRIVACY.md` (`SEC-07`), Windows DPAPI (`CurrentUser`) protects secrets at rest from offline disk theft and other OS users, **not** from malicious processes executing under the same Windows user account.

---

## 3. AI Provider & Gemini Architecture (`apps/backend/app/ai/`)

- **SDK Selection (Verified Against Official Docs & PyPI):** Use the official **`google-genai`** Python SDK (`3.10.0`, Apache-2.0) — avoiding the deprecated `google-generativeai` package. Async streaming uses `await client.aio.models.generate_content_stream(...)` with `google.genai.types.GenerateContentConfig(system_instruction=...)`.
- **Default Model Selection:** **`gemini-3.8-flash`** (verified current on `ai.google.dev/gemini-api/docs/models`, replacing deprecated `gemini-2.5-flash` / `gemini-2.5-pro`), offering low latency, cost efficiency, 1M input / 65k output limits, and strong multilingual English/Hindi/Hinglish reasoning. Configurable via `SAARTHI_GEMINI_MODEL` / `GEMINI_MODEL` without code changes.
- **Provider Abstraction (`ADR-003`):**
  - `base.py`: Abstract `AIProvider` (`get_status`, `generate`, `stream`).
  - `schemas.py`: Strict Pydantic v2 DTOs (`extra='forbid'`, `ChatRole = Literal['user', 'assistant']`).
  - `exceptions.py`: Safe standardized error categories (`MISSING_CREDENTIALS`, `INVALID_CREDENTIALS`, `RATE_LIMITED`, `QUOTA_EXCEEDED`, `PROVIDER_UNAVAILABLE`, `NETWORK_TIMEOUT`, `NETWORK_INTERRUPTED`, `INVALID_REQUEST`, `CONTEXT_TOO_LARGE`, `REQUEST_CANCELLED`, `INTERNAL_ERROR`).
  - `system_prompt.py`: Dedicated Saarthi multilingual system instruction (explicitly forbidding fabricated tool/memory/file claims).
  - `context_policy.py`: Enforces max history turns (`20`) and character caps (`48,000` chars).
  - `mock_provider.py`: Deterministic `MockAIProvider` for CI and offline testing.
  - `gemini/`: `models.py`, `client.py`, `streaming.py`, `provider.py`.

---

## 4. Sidecar Supervision & Backend Communication Architecture

```text
React Renderer (Zero tokens, zero Node)
   ↕ window.saarthiDesktop.chat / ai / system (Typed Preload contextBridge)
Electron Main (Holds 256-bit sessionToken & ephemeral port; supervises sidecar)
   ↕ 127.0.0.1:<ephemeral_port> + Authorization: Bearer <sessionToken>
FastAPI Sidecar (Constant-time token auth + Host check + Request ID logging)
   ↕ AIProvider Interface
GeminiProvider (google-genai) / MockAIProvider
```

- **Sidecar Handshake (`runner.py`):** Binds a socket on `127.0.0.1:0`, prints `{"status":"ready","port":<int>}` to stdout, and serves Uvicorn on that socket.
- **Supervision (`src/main/sidecar.ts`):** Tracks `starting -> ready -> reconnecting -> failed -> stopped`, limits unexpected-exit restarts to max 3 within 60s, and terminates the child process tree (`taskkill /T /F`) cleanly on quit.

---

## 5. Streaming Response & Chat API Design

- **Endpoints (`/api/v1`):**
  - `GET /api/v1/health` — Minimal unauthenticated liveness (`{"status":"ok","version":...}`).
  - `GET /api/v1/ai/status` — Authenticated provider readiness & model config (never exposes keys).
  - `POST /api/v1/chat` — Authenticated synchronous completion.
  - `POST /api/v1/chat/stream` — Authenticated genuine SSE (`text/event-stream`) emitting `event: delta`, `event: complete`, `event: error`.
  - `POST /api/v1/chat/{request_id}/cancel` — Authenticated cancellation of an active request.
- **UI Integration:** `BackendSaarthiChatService` implements `ChatAssistantService`, streaming incremental chunks into `useChatStore`, preserving partial responses if a stream errors/cancels, preventing duplicate concurrent submissions, and supporting user cancellation.

---

## 6. File & Folder Changes Planned

- **Backend (`apps/backend/`):** `pyproject.toml`, `requirements.lock`, `.env.example`, `app/core/config.py`, `app/core/security.py`, `app/core/logging.py`, `app/runner.py`, `app/main.py`, `app/api/chat.py`, `app/ai/*`, `tests/test_*.py`.
- **Desktop (`apps/desktop/`):** `src/shared/contracts.ts`, `src/main/sidecar.ts`, `src/main/chatBridge.ts`, `src/main/ipc.ts`, `src/main/index.ts`, `src/main/security.ts`, `src/preload/index.ts`, `src/renderer/services/*`, `src/renderer/stores/*`, `src/renderer/components/chat/*`, `src/renderer/components/dashboard/*`, `src/renderer/components/layout/TopBar.tsx`, `tests/*`.
- **Scripts & Docs:** `scripts/dev.ps1` (remove separate backend launch since Main supervises sidecar cleanly), `README.md`, `docs/DEPENDENCY-REGISTER.md`, `docs/DEVELOPMENT-SETUP.md`, `docs/ENVIRONMENT-CONFIGURATION.md`, `docs/phase-4/*`.

---

## 7. Test Strategy, Performance & Risks

- **Tests:** Backend unit/API tests (`MockAIProvider`, auth, validation, streaming, cancellation, timeouts, error mapping); Electron unit/integration tests (token generation, sidecar lifecycle, SSE parser, IPC validation, E2E Main ↔ FastAPI ↔ MockProvider stream); Renderer tests (streaming chunks, cancel, partial-content retention on error, duplicate guard); Security scans (`validate_repo.py` checking built `dist/renderer` for secrets/tokens).
- **Performance Targets (Measured in Phase 4):** Measure sidecar startup time, Phase 4 combined Electron + FastAPI RAM on this `5.85 GB` usable-RAM host, and streaming responsiveness.
- **Risks:** `google-genai` async stream close/cancellation edge cases on Windows; preventing orphan `python.exe` sidecars on abrupt dev stops; ensuring `0` credential leakage in structured logs.
