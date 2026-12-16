# Phase 4 Security Verification Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P4-SEC` |
| **Aligned With** | `docs/08-SECURITY-AND-PRIVACY.md`, `ADR-002`, `ADR-005` |

---

## 1. Zero-Trust Renderer & Preload Boundary

| Control | Implementation Verified | Verification Evidence |
| :--- | :--- | :--- |
| Electron `webPreferences` | `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, `webSecurity: true`, `allowRunningInsecureContent: false` | `apps/desktop/src/main/security.ts`, `tests/security-defaults.test.tsx` |
| CSP Policy | `script-src 'self'`, `object-src 'none'`, no `unsafe-eval`, loopback HMR WS permitted only when unpackaged | `tests/security-defaults.test.tsx` |
| Preload Bridge Isolation | `apps/desktop/src/preload/index.ts` wraps `ipcRenderer.invoke` / `ipcRenderer.on` strictly with `IPC_CHANNELS.*` constants and never forwards `IpcRendererEvent` | `tests/infrastructure/validate_repo.py`, `tests/security-defaults.test.tsx` |
| Zero Secret Exposure in Renderer | No `SAARTHI_AUTH_TOKEN`, `GEMINI_API_KEY`, `getBackendBootstrap`, bearer headers, or `generativelanguage.googleapis.com` in `src/preload/`, `src/renderer/`, or Vite bundle (`dist/renderer/`) | Verified by `tests/security-defaults.test.tsx` + built-asset scan inside `tests/infrastructure/validate_repo.py` (`exit 0`) |
| No Public API Key UI (`OQ-01`) | Settings `AI Providers` displays read-only provider/sidecar status only; zero key input fields | Verified in `tests/phase4-streaming-ui.test.tsx` |

---

## 2. Backend & Main-to-Sidecar Authentication

1. **Ephemeral Session Token:** `SidecarSupervisor.generateSessionAuthToken()` creates a fresh 32-byte (`256-bit`) cryptographically random hex secret per start/restart and injects it solely in child process env (`SAARTHI_AUTH_TOKEN`), never CLI args or files.
2. **Loopback Socket & Host Binding:** `AppSettings.host` validates `Literal["127.0.0.1"]` (rejecting `0.0.0.0`); `runner.py` binds TCP sockets directly to `127.0.0.1` (`port=0` default); `verify_loopback_host` rejects non-loopback `Host` headers (`403`).
3. **Constant-Time Verification (`apps/backend/app/core/security.py`):** `verify_bearer_auth` validates Bearer headers via `hmac.compare_digest` and fails closed (`503`) if auth token is uninitialized.
4. **Authenticated Controlled Shutdown (`POST /api/v1/system/shutdown`):** Protected by both `verify_loopback_host` and `verify_bearer_auth` (`401` on missing/invalid Bearer auth, tested in `test_auth.py`), sets `accepting_requests = False` (rejecting new `/api/v1/chat` and `/api/v1/chat/stream` calls with `503`), sets all active `asyncio.Event` cancellations, and sets Uvicorn `should_exit = True`. Unauthenticated shutdown routes are strictly disallowed.
5. **OpenAPI Disabled:** `create_app` sets `docs_url=None`, `redoc_url=None`, `openapi_url=None`.

---

## 3. Input Validation, Output Sanitization & Secret Redaction

- **IPC Payload Validation (`apps/desktop/src/main/security.ts`):** `validateChatStreamPayload` and `validateRequestId` reject non-object payloads, extra unknown properties, empty/oversized messages (`>16000`), `role: "system"` turns, oversized history (`>40`), and malformed `requestId`s before HTTP forwarding.
- **Backend Validation:** `ChatCompletionRequest` and `ChatMessageTurn` (`apps/backend/app/ai/schemas.py`) enforce `ConfigDict(extra="forbid")`, regex `request_id`, non-blank bounded prompts, and `'user' | 'assistant'` history turns only.
- **Secret-Redacting Logging (`apps/backend/app/core/logging.py` & `sidecar.ts`):** `SecretRedactingFilter` / `redact_secrets` and `scrubSensitiveOutput` scrub `Bearer ...`, `AIza...` / `AQ.` Google API keys, and env assignments before logs or stderr error surfaces. Conversation prompts and full AI responses are not logged at info level.
- **Built-Asset & Template Hygiene Check (`tests/infrastructure/validate_repo.py`):** Scans `apps/desktop/dist/renderer/**/*.{js,html,css}` after `vite build`, fails if any `.env` file is Git-tracked or unignored, and fails if any `.env.example` template contains non-empty `GEMINI_API_KEY` or secret key patterns (`AIza...`, `AQ.`, `sk-`), while allowing properly gitignored local `.env` files for live Gemini development.
- **Live Key Hygiene Incident Remediated:** During Phase 4 closure, a user-provided key placed temporarily into `apps/backend/.env.example` was relocated immediately into gitignored `apps/backend/.env`, `apps/backend/.env.example` was restored to `GEMINI_API_KEY=`, and key rotation is advised as standard defense-in-depth.

---

## 4. Documented Threat Boundaries & Limitations

- **Same-User Windows Processes:** Per `docs/08-SECURITY-AND-PRIVACY.md` and `ADR-002`, in-memory tokens and future Windows DPAPI secrets do NOT protect against malicious software executing with full privileges under the same logged-in Windows user account.
- **Development `.env` Hygiene:** Local developer `.env` files remain strictly gitignored (`.gitignore`), validated absent by `validate_repo.py`. Production Windows DPAPI credential storage awaits Phase 5/vault integration and `OQ-01` resolution.
