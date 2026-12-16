# Phase 4 Architecture Decisions

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P4-ADR` |
| **Phase** | Phase 4 — AI Brain Integration & Secure Gemini Connectivity |
| **Aligned With** | `ADR-002` (FastAPI Sidecar), `ADR-003` (LLMProvider Abstraction), `DOC-07` |

---

## Decision 1: Electron Main-Owned Sidecar Supervision (`SidecarSupervisor`)
- **Decision:** Implement `SidecarSupervisor` (`apps/desktop/src/main/sidecar.ts`) directly inside Electron Main to generate a fresh 256-bit `crypto.randomBytes(32).toString('hex')` session token (`SAARTHI_AUTH_TOKEN`), spawn Python `.venv` (`python -m app.runner --port 0`) with `ELECTRON_RUN_AS_NODE` stripped, wait for single-line JSON readiness (`{"status":"ready","port":<int>}`) + HTTP health probe, bound restarts (maximum `3` restarts in `60,000 ms` with backoff), and execute ordered 6-step shutdown on `before-quit`:
  1. Transition to `'stopping'` (`getConnectionConfig()` returns `null` to stop new AI requests).
  2. Cancel active SSE streams cleanly via `beforeStop` (`MainChatBridge.cancelAll()`).
  3. Initiate authenticated controlled shutdown (`POST /api/v1/system/shutdown` with `Bearer` token and `Connection: close`).
  4. Wait up to `gracefulShutdownTimeoutMs` (`3000 ms`) for clean OS process exit.
  5. Fall back to `taskkill.exe /PID <pid> /T /F` **only** if graceful shutdown times out or fails.
  6. Clear internal port/token/child handles and transition to `'stopped'`.
- **Rationale:** Matches Phase 1 `ADR-002` and `DOC-07`, ensures Uvicorn executes ASGI lifespan teardown and socket cleanup cleanly under normal shutdown (`648–651 ms` total window close measured), avoids unnecessary forced kills in normal operation, while preserving `taskkill /T /F` protection against hung grandchild processes.

## Decision 2: Node `node:http` SSE Mediation in Electron Main (`MainChatBridge`)
- **Decision:** Mediate all authenticated backend requests (`GET /api/v1/ai/status`, `POST /api/v1/chat/stream`, `POST /api/v1/chat/{request_id}/cancel`) inside `apps/desktop/src/main/chatBridge.ts` using Node's `node:http` module targeting `127.0.0.1:<port>`, parsing SSE frames incrementally and emitting only structured `ChatStreamEvent` objects (`delta`, `complete`, `error`) to the originating `WebContents`.
- **Rationale:** Guarantees Chromium Renderer and Preload never hold bearer tokens, internal ports, or raw HTTP sockets, while delivering true chunk-by-chunk token streaming without buffering the entire response and immediately freeing active stream slots upon terminal event emission.

## Decision 3: `LLMProvider` Abstraction + Deterministic `MockAIProvider`
- **Decision:** Route `/api/v1/ai/status`, `/api/v1/chat`, and `/api/v1/chat/stream` through the abstract `LLMProvider` protocol (`apps/backend/app/ai/base.py`), implemented by `GeminiAIProvider` (`google-genai==3.10.0`) and `MockAIProvider` (`apps/backend/app/ai/mock_provider.py`).
- **Rationale:** Preserves `ADR-003` provider replaceability and allows full end-to-end automated verification (including real loopback FastAPI HTTP + SSE streaming from Electron Main -> Zustand store) without requiring live Gemini credentials in CI or offline runs.

## Decision 4: Preservation of Phase 1 Open Questions (`OQ-01`–`OQ-04`)
- **Decision:** Keep credential ownership & monetization (`OQ-01`) undecided and excluded from Renderer UI. No API key input field, subscription check, or user-facing credential vault form was added. Runtime keys come exclusively from ignored local `.env` / backend environment injection.
- **Rationale:** Respects Phase 1 governance boundaries and avoids locking Saarthi into BYOK vs managed subscription assumptions prior to product owner sign-off.

## Decision 5: Ephemeral In-Memory Conversation State Only
- **Decision:** Keep active conversation messages and history turns in Zustand in-memory state (`useChatStore.ts`) during Phase 4, with server-enforced turn/character bounds (`build_bounded_context`).
- **Rationale:** SQLite schema creation (`conversations`, `messages`, WAL, FTS5) belongs to Phase 5 (`13-COMPLETE-12-PHASE-ROADMAP.md`).

## Decision 6: Stateless `generate_content_stream()` Over Interactions API in Phase 4
- **Decision:** Keep `client.aio.models.generate_content_stream(...)` in `apps/backend/app/ai/gemini/streaming.py` rather than migrating to Google's newer stateful `client.interactions.create(..., stream=True)` API.
- **Rationale:** Stateless client-supplied history fits Saarthi's `LLMProvider` abstraction (`ADR-003`), explicit client-side context limits (`build_bounded_context`), and upcoming local-first Phase 5 SQLite ownership without binding conversation identity to cloud-managed `interaction_id` state. Because all SDK types are encapsulated inside `apps/backend/app/ai/gemini/`, any later adoption of Interactions remains localized to that adapter.

## Decision 7: Authenticated Controlled Shutdown Endpoint Over Unconditional Process Kill
- **Decision:** Expose `POST /api/v1/system/shutdown` inside `apps/backend/app/main.py` guarded by `verify_loopback_host` + constant-time `verify_bearer_auth`, paired with `Connection: close` (`agent: false`) from Electron Main HTTP clients.
- **Rationale:** On Windows, signalling a `.venv\Scripts\python.exe` GUI-spawned launcher with `SIGTERM` / `child.kill()` terminates the shim and leaves the underlying `python.exe` orphaned, whereas HTTP `keep-alive` delays Uvicorn exit. Sending an authenticated shutdown command cleanly sets `accepting_requests = False`, aborts backend request events, triggers `server.should_exit = True`, and allows the OS child tree to exit naturally within ~0.4–0.65s without force-killing normal exits.
