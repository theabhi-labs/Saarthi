# 07 — API & Inter-Process Communication Contracts

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-07` |
| **Version** | `1.1.0-phase1-audited` |
| **Transport Boundaries** | (1) Renderer <-> Preload (`contextBridge` narrow domain API), (2) Preload <-> Main (`ipcMain/ipcRenderer`), (3) **Electron Main <-> FastAPI** (`127.0.0.1` HTTP + SSE + WebSocket) |
| **Schema Validation** | TypeScript strict interfaces (Desktop/IPC) + Pydantic v2 models (Backend) |

---

## 1. Zero-Trust Renderer Communication & Auth Topology

1. **Exclusive Token Ownership in Electron Main (`COMP-FE-MAIN`):**
   - On launch, Electron Main generates a 32-byte (`256-bit`) cryptographically random `session_token` in memory.
   - Electron Main spawns the Python FastAPI sidecar, passing `JARVIS_AUTH_TOKEN` via environment/stdin pipe (never CLI arguments) and `PORT=0`.
   - Python binds strictly to `127.0.0.1:<ephemeral_port>` and emits `{"status":"ready","port":<int>}` to stdout.
   - **Electron Main retains `{ port, session_token }` exclusively in Main-process memory.** Neither `session_token`, `port`, nor raw localhost URLs are ever exposed to the React Renderer (`COMP-FE-UI`) or `window.jarvisDesktop`.
2. **Scoped Preload Bridge (`COMP-FE-BRIDGE`):**
   - Preload exposes **only narrowly scoped, typed domain operations** (`window.jarvisDesktop.*`).
   - There is **no** `getBackendBootstrap()`, **no** generic HTTP proxy (`fetchBackend(url, ...)`), **no** arbitrary `ipcRenderer.invoke(channel, ...)`, and **no** filesystem/process spawning API exposed to the Renderer.
   - On every `ipcMain.handle` / `ipcMain.on` call, Electron Main verifies `event.senderFrame.url` matches the trusted application origin (`app://` or verified dev server origin) and validates input arguments before forwarding to FastAPI.
3. **Backend Defense-in-Depth (`COMP-BE-API`):**
   - Every HTTP request (except `/api/v1/health`) must carry `Authorization: Bearer <session_token>` verified with `hmac.compare_digest`, plus `Host: 127.0.0.1:<port>` check.
   - Every WebSocket upgrade initiated by Electron Main must authenticate via `Sec-WebSocket-Protocol` / auth header and loopback `Host` check.
   - FastAPI rejects cross-origin browser requests (`CORS` disabled) and validates every payload with Pydantic (`extra='forbid'` on sensitive/tool schemas).

---

## 2. Electron Preload <-> Main Typed Domain IPC Contract (`window.jarvisDesktop`)

The Renderer **never** imports Electron or Node modules. `COMP-FE-BRIDGE` exposes only the following typed domain methods:

| Namespace / Method | Direction | Payload / Return | Security & Validation Rule |
| :--- | :--- | :--- | :--- |
| **`system.getInfo()`** | Renderer -> Main | `{ appVersion, totalRamGb, reducedMotion, theme, osVersion }` | Read-only OS/hardware hints for 2D/3D fallback; zero tokens/ports |
| **`system.getStatus()`** | Renderer -> Main | `{ online, activeProvider, voiceReady, activeTaskCount }` | Main queries `/api/v1/system/status` |
| **`system.windowControl(action)`** | Renderer -> Main | `'minimize' \| 'maximize' \| 'hide_to_tray' \| 'close'` | Strict enum check in Main |
| **`system.selectWorkspaceFolder()`** | Renderer -> Main | `{ canceled: boolean, path?: string }` | Native OS `dialog.showOpenDialog` in Main |
| **`system.onBackendState(cb)`** | Main -> Renderer | `{ state: 'starting' \| 'ready' \| 'reconnecting' \| 'crashed', message?: string }` | Returns `unsubscribe()` cleanup |
| **`system.onHotkeyTriggered(cb)`** | Main -> Renderer | `{ action: 'toggle_chat' \| 'ptt_toggle' \| 'kill_switch' }` | Returns `unsubscribe()` cleanup |
| **`settings.get()` / `settings.update(patch)`** | Renderer -> Main | `{ languageMode, memoryCaptureMode, orbMode, retentionDays, theme }` | Validated against settings schema |
| **`secrets.setProviderKey(provider, apiKey)`** / `deleteProviderKey(provider)` / `getProviderKeyStatus(provider)` | Renderer -> Main | `{ configured: boolean, masked?: string }` | Write-only key submission; Main forwards to DPAPI vault; plaintext key never returned |
| **`onboarding.complete(payload)`** | Renderer -> Main | `{ privacyAcknowledged: true, languageMode, grantedFolders: string[] }` | Explicit consent required |
| **`conversations.list()` / `create(req)` / `update(id, patch)` / `delete(id)` / `getMessages(id, cursor)`** | Renderer -> Main | Typed conversation & message DTOs | Persisted CRUD (`FR-004`) |
| **`conversations.startIncognitoSession()` / `endIncognitoSession(sessionId)`** *(v1.0)* | Renderer -> Main | `{ sessionId: string, persisted: false }` | Purely in-memory backend session (`FR-005`) |
| **`conversations.sendTurn(convId, req)`** | Renderer -> Main | Returns `{ turnId: string }` immediately | Main opens authenticated SSE request with `AbortController` |
| **`conversations.cancelTurn(turnId)`** | Renderer -> Main | `{ cancelled: boolean }` | Aborts Main `AbortController` + sends backend cancel call |
| **`conversations.onTurnEvent(cb)`** | Main -> Renderer | `{ turnId: string, event: TurnStreamEvent }` | Scoped SSE delta/citation/memory/error forwarding |
| **`memories.search(query)` / `create(req)` / `update(id, patch)` / `delete(id)` / `export(format)`** | Renderer -> Main | Typed memory DTOs | `export` uses safe Main save-dialog |
| **`tasks.get(taskId)` / `submitApproval(req)` / `resumeHandoff(req)` / `abort(taskId)`** | Renderer -> Main | Exact `approvalId` + `argsSha256` binding | Single-use approval enforcement (`ADR-005`) |
| **`tasks.onEvent(cb)`** | Main -> Renderer | Typed `TaskRealtimeEvent` | Forwarded from Main-owned `WS /api/v1/ws/events` |
| **`voice.startSession(req)` / `sendAudioChunk(sessionId, pcm)` / `endSpeech(sessionId)` / `cancel(sessionId)`** | Renderer -> Main | `{ sessionId: string }` / `ArrayBuffer` (max frame cap) | Main owns authenticated `WS /api/v1/ws/voice` |
| **`voice.onEvent(cb)`** | Main -> Renderer | `{ sessionId: string, event: VoiceStreamEvent }` | Streams transcripts & audio chunks cleanly |
| **`permissions.list()` / `grant(req)` / `revoke(id)`** | Renderer -> Main | Typed permission grant DTOs | Folder/app/domain/UIA scopes |
| **`audit.query(filter)` / `privacy.wipeAll(confirmPhrase)`** | Renderer -> Main | Typed audit entries / `{ wiped: boolean }` | Requires `"DELETE_ALL_LOCAL_DATA"` |

---

## 3. Streaming, Cancellation, Errors & Reconnects Across the Boundary

1. **Streaming Chat Turns (SSE via Main):**
   - Renderer calls `conversations.sendTurn(convId, req)` and receives a Main-generated `turnId`.
   - Main initiates `POST /api/v1/conversations/{id}/turns` with `Authorization: Bearer <session_token>` and an `AbortController`.
   - As SSE events arrive from FastAPI, Main validates the JSON payload and forwards typed `{ turnId, event }` messages to the originating `webContents` via `conversations:onTurnEvent`.
   - If the user clicks Stop or presses `Esc`, Renderer calls `conversations.cancelTurn(turnId)`. Main aborts the HTTP stream immediately and fires `POST /api/v1/conversations/{id}/turns/{turnId}/cancel` so Python cancels the upstream AI call cleanly.
2. **Real-Time Events & Voice WebSockets (Main-Owned):**
   - Electron Main establishes `WS /api/v1/ws/events` once the sidecar reports `ready` and maintains it for the app's lifetime.
   - If the WebSocket drops unexpectedly while the sidecar process is alive, Main marks `system:onBackendState('reconnecting')` and reconnects with exponential backoff (`1s`, `2s`, `5s`, capped at `10s`), then requests a state sync for active tasks.
   - For voice, Main opens `WS /api/v1/ws/voice` per `voice.startSession`, relays bounded `16 kHz PCM` chunks (`<= 16 KB/frame` cap enforced in Main), and closes the WS cleanly on `voice.cancel` or `voice.turn_done`—never auto-reconnecting a half-finished audio stream silently (instead emitting a clean `voice.error { retryable: true }` so the user knows the mic is closed).
3. **Structured Error Normalization:**
   - Main strips transport details (loopback port, raw stack traces, auth headers) and returns normalized `{ code, message, retryable }` errors to Renderer.

---

## 4. Backend REST API Contracts (Main -> FastAPI `/api/v1`)

All REST endpoints reside on `127.0.0.1:<ephemeral_port>` and use standard JSON envelopes (`{ "data": ..., "meta": ... }` or `{ "error": { "code": "...", "message": "...", "retryable": bool } }`).

### 4.1 System, Health & Settings
| Endpoint | Method | Purpose | Request / Response Key Fields |
| :--- | :--- | :--- | :--- |
| `/api/v1/health` | `GET` | Liveness check (minimal unauth) | `{ status: "ok", version: string }` |
| `/api/v1/system/status` | `GET` | Detailed runtime status (auth) | `{ online: bool, active_provider: string, voice_ready: bool, active_task_count: int }` |
| `/api/v1/settings` | `GET` / `PATCH` | Read or update non-secret preferences | `{ language_mode, memory_capture_mode, orb_mode: 'auto'\|'2d'\|'3d', retention_days, theme }` |
| `/api/v1/secrets/provider-key` | `PUT` / `DELETE` / `GET` | Store/remove/check API key in DPAPI Vault | `PUT { provider, api_key }` -> `{ configured: true, masked: "AIza...89ab" }` (never returns plaintext key) |
| `/api/v1/onboarding/complete` | `POST` | Record privacy consent & initial grants | `{ privacy_acknowledged: true, language_mode, granted_folders: string[] }` |

### 4.2 Conversations, Incognito Sessions & Streaming Chat
| Endpoint | Method | Purpose | Key Fields |
| :--- | :--- | :--- | :--- |
| `/api/v1/conversations` | `GET` / `POST` | List or create **persisted** conversation | `POST { title?, language_mode? }` |
| `/api/v1/conversations/{id}` | `PATCH` / `DELETE` | Rename, archive, or permanently delete | `PATCH { title?, is_archived? }` |
| `/api/v1/conversations/{id}/messages` | `GET` | Paginated message history | Query: `limit`, `before_id` |
| `/api/v1/conversations/{id}/turns` | `POST` | Submit user prompt & stream SSE response | Req: `{ turn_id, content, input_mode: 'text', attachments?: FileRef[] }` -> **SSE Event Stream** |
| `/api/v1/conversations/{id}/turns/{turn_id}/cancel` | `POST` | Cancel active SSE turn | `{ cancelled: bool }` |
| `/api/v1/incognito-sessions` | `POST` / `DELETE` | Start/end **in-memory-only** ephemeral session (`FR-005`, v1.0) | `{ session_id, persisted: false }` (zero SQLite rows written) |

#### SSE Stream Events (`/turns`)
- `event: token` -> `{ delta: string }`
- `event: memory_proposed` -> `{ candidate_id: string, category: string, content: string }`
- `event: task_created` -> `{ task_id: string, goal_summary: string, state: TaskState, steps: TaskStepSummary[] }`
- `event: citation` -> `{ source_type: 'file'\|'web'\|'memory', label: string, ref: string }`
- `event: turn_complete` -> `{ message_id: string, finish_reason: 'stop'\|'cancelled'\|'error' }`
- `event: error` -> `{ code: string, message: string, retryable: bool }`

### 4.3 Memory Management
| Endpoint | Method | Purpose | Key Fields |
| :--- | :--- | :--- | :--- |
| `/api/v1/memories` | `GET` | Search/filter memories (FTS5 + Hinglish normalizer) | Query: `q`, `category`, `status`, `limit` |
| `/api/v1/memories` | `POST` | Confirm a proposed memory or manually add | `{ category, content, is_pinned?, source_conversation_id? }` |
| `/api/v1/memories/{id}` | `PATCH` / `DELETE` | Edit, pin/unpin, or permanently delete | `PATCH { content?, category?, is_pinned? }` |
| `/api/v1/memories/export` | `GET` | Export memories as JSON or Markdown | Query: `format=json\|md` |

### 4.4 Agent Tasks, Exact Single-Use Approvals & Kill Switch
| Endpoint | Method | Purpose | Key Fields |
| :--- | :--- | :--- | :--- |
| `/api/v1/tasks/{task_id}` | `GET` | Fetch full task plan, steps, and execution history | `TaskDetail` (states match `DOC-06`/`DOC-09`) |
| `/api/v1/tasks/{task_id}/approve` | `POST` | Approve or deny a specific pending `action_approvals` challenge | `{ approval_id: string, step_id: string, args_sha256: string, decision: 'approve_once' \| 'deny', grant_session_scope?: bool }` *(no `edited_args`; modified arguments require re-planning a new `approval_id`)* |
| `/api/v1/tasks/{task_id}/resume-handoff` | `POST` | Notify agent that user completed login/CAPTCHA/2FA | `{ step_id: string, user_note?: string }` |
| `/api/v1/tasks/{task_id}/abort` | `POST` | Immediate Kill Switch for active task | `{ reason: 'user_kill_switch' }` |

### 4.5 Permissions, Audit & Data Erasure
| Endpoint | Method | Purpose | Key Fields |
| :--- | :--- | :--- | :--- |
| `/api/v1/permissions` | `GET` / `POST` / `DELETE` | View, grant, or revoke workspace folders / apps / domains | `{ capability_type, scope_target, grant_mode }` |
| `/api/v1/audit-logs` | `GET` | Query local security/action audit logs | Query: `event_type`, `decision`, `from`, `to`, `limit` |
| `/api/v1/privacy/wipe-all` | `POST` | 1-click full local data deletion (`NFR-015`) | `{ confirm_phrase: "DELETE_ALL_LOCAL_DATA" }` |

---

## 5. Backend WebSocket Contracts (Main <-> FastAPI)

### 5.1 Task & Notification Stream (`WS /api/v1/ws/events`)
Server-to-Main push channel (forwarded via scoped IPC to Renderer):
- `task.state_changed`: `{ task_id, state: 'planning'|'awaiting_approval'|'executing'|'awaiting_human_handoff'|'observing'|'verifying'|'recovering'|'completed'|'failed'|'aborted' }`
- `task.step_updated`: `{ task_id, step_id, status, summary }`
- `task.approval_required`: `{ approval_id, task_id, step_id, tool_name, risk_tier, target_preview, args_canonical_preview, args_sha256, expires_at }`
- `task.handoff_required`: `{ task_id, step_id, reason: 'login'|'captcha'|'2fa'|'payment', instructions }`
- `task.completed` / `task.failed` / `task.aborted`: `{ task_id, summary }`
- `system.network_changed`: `{ online: bool }`

### 5.2 Voice Session Stream (`WS /api/v1/ws/voice`)
Bidirectional WebSocket (Main <-> FastAPI):
- **Main -> Backend:**
  - `voice.start`: `{ session_id, conversation_id, mode: 'ptt'|'hands_free', sample_rate: 16000, encoding: 'pcm_s16le' }`
  - Binary frames: raw 16 kHz mono PCM audio chunks (20–40 ms frames)
  - `voice.end_speech`: signals PTT button release
  - `voice.cancel`: immediate barge-in / kill playback
- **Backend -> Main:**
  - `voice.transcript_partial` / `voice.transcript_final`: `{ text: string, detected_language?: string }`
  - `voice.assistant_text_delta`: `{ delta: string }`
  - Binary frames: streamed assistant audio output chunks
  - `voice.turn_done` / `voice.error`: `{ reason, retryable? }`

---

## 6. Contract Governance Rules
1. Every REST, SSE, and WS payload is validated by **Pydantic v2** on ingress and egress in Python.
2. OpenAPI JSON schema generated by FastAPI will be used in Phase 2+ to generate/verify TypeScript IPC & DTO types automatically (`DOC-11`), preventing drift across Renderer, Preload, Main, and FastAPI.
3. Unknown fields in tool execution requests, IPC calls, or approval payloads are rejected (`extra='forbid'`).
