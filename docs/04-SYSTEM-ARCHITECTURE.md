# 04 — System Architecture: JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-04` |
| **Version** | `1.1.0-phase1-audited` |
| **Status** | Audited Phase 1 Baseline |
| **Related ADRs** | `ADR-001`, `ADR-002`, `ADR-003`, `ADR-004`, `ADR-005` |

---

## 1. Architectural Principles

1. **Modular Monolith + Single Local Sidecar (No Microservices):** A consumer desktop app runs on a single Windows machine with an 8 GB RAM constraint. We use two coordinated OS processes—**Electron Desktop Shell** and **Python FastAPI Local Backend**—plus ephemeral **Playwright Browser** child processes when needed. No Docker, Redis, RabbitMQ, or distributed microservices.
2. **Zero-Trust Renderer & Strict Boundary Isolation:** The React Renderer (`COMP-FE-UI`) is completely untrusted with OS privileges, raw credentials, or direct backend network access (`sandbox: true`, `contextIsolation: true`, `nodeIntegration: false`). All communication crosses a **Renderer → Preload (`contextBridge`) → Electron Main → FastAPI** boundary. Electron Main exclusively holds the backend bearer token and authenticates loopback requests; Preload exposes only narrowly scoped, typed domain operations (no generic HTTP proxy or arbitrary IPC).
3. **Defense-in-Depth Backend Validation:** Even though Electron Main authenticates requests, the Python FastAPI Backend (`COMP-BE-API`) and Policy Engine (`COMP-SEC-POLICY`) independently validate bearer tokens, Pydantic schemas, risk tiers, path containment, and one-time approval bindings.
4. **Cloud-First AI Behind Provider Abstraction (`ADR-003`):** Heavy reasoning and live voice run via external cloud APIs (Gemini API / Gemini Live API by default) through narrow internal interfaces (`LLMProvider`, `VoiceProvider`), protecting the 8 GB RAM budget and allowing provider substitution without UI/agent rewrites.
5. **Local-First User Data (`ADR-004`):** Chat history, preferences, long-term memory (SQLite + FTS5), and audit logs stay on the user's Windows drive by default. Cloud transfers are minimal, explicit, and disclosed.
6. **Untrusted-Input & Least-Privilege Agency (`ADR-005`):** Web pages, local files, and third-party messages are treated as untrusted data. Every AI-proposed tool call is schema-validated, risk-classified, and checked against explicit user grants and exact single-use approvals before execution.

---

## 2. High-Level Process & Component Architecture

```mermaid
flowchart TB
    subgraph Windows["Windows 10/11 User Space (Non-Elevated)"]
        subgraph ElectronProc["Electron Process Group"]
            Renderer["COMP-FE-UI: React + TypeScript Renderer<br/>(Sandboxed, Zero Credentials, Optional 2D/3D Orb)"]
            Preload["COMP-FE-BRIDGE: Preload Script<br/>(contextBridge Narrow Typed Domain API Only)"]
            Main["COMP-FE-MAIN: Electron Main Process<br/>(Tray, Hotkeys, Sidecar Supervisor, Exclusive Auth Token Holder)"]
        end

        subgraph PythonProc["Python FastAPI Sidecar (127.0.0.1:ephemeral, Bearer Token)"]
            API["COMP-BE-API: FastAPI HTTP + WebSocket Gateway<br/>(Pydantic Contracts, Token Auth Middleware)"]
            Orch["COMP-BE-ORCH: Conversation & Voice Orchestrator<br/>(Streaming Turn Loop, Audio Session)"]
            Agent["COMP-BE-AGENT: Agent Lifecycle Engine<br/>(Plan -> Gate -> Execute -> Observe -> Verify -> Recover)"]
            Policy["COMP-SEC-POLICY: Policy & Permission Engine<br/>(Path Sandbox, Risk Tiers, Single-Use Approval Binding)"]
            Secrets["COMP-SEC-VAULT: Secrets Vault Adapter<br/>(Windows DPAPI / CryptProtectData)"]
            Memory["COMP-DATA-MEM: Memory & Storage Service<br/>(SQLite WAL + FTS5 + Hinglish Normalizer)"]
            AIAdapt["COMP-AI-ADAPT: AI Provider Abstraction<br/>(LLMProvider / VoiceProvider Interfaces)"]
            Exec["COMP-AUTO-EXEC: Sandboxed Tool Executors<br/>(Scoped FS, App Launcher, Playwright, UIA, Docs)"]
        end

        subgraph LocalStore["Local AppData (%LOCALAPPDATA%/JARVIS)"]
            DB[("jarvis.db<br/>SQLite + FTS5")]
            Vault[("DPAPI-Encrypted<br/>Secrets")]
            PWProfile["Isolated Playwright<br/>Browser Profile"]
        end

        PWBrowser["Child Chromium Process<br/>(Playwright, Isolated Profile)"]
    end

    subgraph Cloud["External Cloud Services (Explicitly Disclosed)"]
        Gemini["Gemini API & Gemini Live API<br/>(Default Provider Adapter)"]
        OAuthApps["Third-Party Integrations (v1.0)<br/>(Calendar / Email / Notion via OAuth PKCE)"]
    end

    Renderer <-->|"Scoped Typed Domain API"| Preload
    Preload <-->|"Validated IPC Channels"| Main
    Main -->|"Spawns & Supervises (stdin/env token)"| API
    Main <-->|"Authenticated HTTP/SSE/WS on 127.0.0.1<br/>(Bearer Token Held Exclusively in Main)"| API

    API --> Orch
    API --> Memory
    Orch --> AIAdapt
    Orch --> Agent
    Agent --> Policy
    Policy --> Exec
    Agent --> Memory
    Exec --> PWBrowser
    PWBrowser -.->|"Untrusted DOM"| Exec
    Memory <--> DB
    Secrets <--> Vault
    AIAdapt <--> Secrets
    AIAdapt <-->|"TLS 1.2+"| Gemini
    Exec <-->|"TLS 1.2+ (v1.0)"| OAuthApps
```

---

## 3. Component Boundaries & Responsibilities

| Component ID | Process | Responsibilities | Explicit Boundary (What It Must NOT Do) |
| :--- | :--- | :--- | :--- |
| **`COMP-FE-UI`** | Electron Renderer | Chat UI, voice PTT controls, Memory Inspector, Task/Approval Cards, Settings, Onboarding, optional 2D/3D visualizer. | Must NOT access Node `fs`, `child_process`, backend bearer tokens, backend ports/URLs, generic HTTP proxies, API keys, or SQLite directly. |
| **`COMP-FE-BRIDGE`** | Electron Preload | Exposes a minimal, strictly typed `window.jarvisDesktop` domain API via `contextBridge` (scoped chat, voice, memory, task approval, settings, and window/dialog actions). | Must NOT expose raw `ipcRenderer.send/on`, `authToken`, backend port, generic `fetchBackend()` proxy, or arbitrary Node modules. |
| **`COMP-FE-MAIN`** | Electron Main | Single-instance lock, system tray, global shortcuts, spawns Python sidecar with random bearer token, **exclusively holds `session_token`**, authenticates HTTP/SSE/WS calls to `127.0.0.1`, manages stream cancellation/reconnects, validates IPC caller `senderFrame` origin, handles native folder picker dialogs. | Must NOT leak `session_token` to Renderer, expose generic HTTP proxy IPC, run AI logic, parse untrusted web DOMs, or bypass Python Policy Engine. |
| **`COMP-BE-API`** | Python FastAPI | Loopback-only (`127.0.0.1`) REST + SSE + WebSocket server, constant-time bearer token auth middleware, `Host` header validation, Pydantic request/response validation. | Must NOT bind to `0.0.0.0` or accept unauthenticated requests (except minimal `/api/v1/health` liveness). |
| **`COMP-BE-ORCH`** | Python FastAPI | Coordinates chat turns, context window assembly (system prompt + FTS5 retrieved memories + sanitized history), voice audio framing, and turn cancellation tokens. | Must NOT inject raw DPAPI secrets into model context, directly write files, or trigger tools bypassing `COMP-BE-AGENT` & `COMP-SEC-POLICY`. |
| **`COMP-AI-ADAPT`** | Python FastAPI | Abstract `LLMProvider` and `VoiceProvider` interfaces; Gemini API & Gemini Live API concrete adapters; retry/backoff, timeout, and structured tool-call parsing. | Must NOT contain UI state, DB SQL, or permission bypass logic. |
| **`COMP-BE-AGENT`** | Python FastAPI | Persistent state machine (`planning -> awaiting_approval -> executing -> observing -> verifying -> recovering -> completed/failed/aborted`), step budgets, human handoff suspension. | Must NOT directly execute OS primitives; always dispatches via `COMP-SEC-POLICY` -> `COMP-AUTO-EXEC`. |
| **`COMP-SEC-POLICY`** | Python FastAPI | Evaluates risk tiers (`Tier 0–3`), enforces folder/domain/app allowlists, blocks path traversal/symlinks, verifies and consumes single-use exact `action_approvals` bindings (`args_sha256`), emits `audit_logs`. | Must NOT auto-elevate `Tier 3` actions, reuse an approval for modified arguments, or trust raw LLM output without schema + policy validation. |
| **`COMP-SEC-VAULT`** | Python FastAPI | Stores/retrieves API keys and OAuth tokens using Windows DPAPI (`CryptProtectData` / `keyring` WinVault). | Must NOT log secrets, place secrets in LLM prompts, or return raw secrets over API/IPC (returns masked preview `****1234` only). |
| **`COMP-DATA-MEM`** | Python FastAPI | SQLite WAL connection pool, schema migrations, FTS5 indexing, Hinglish token normalization, retention purging, append-only audit log writes. | Must NOT store unencrypted API keys or raw sensitive credentials. |
| **`COMP-AUTO-EXEC`** | Python FastAPI | Concrete tool runners: Scoped FS, Safe App Launcher, Playwright Isolated Browser, Document Parsers, Windows UIA (`pywinauto` in v1.0), OAuth Connectors (v1.0). | Must NOT run arbitrary shell commands (`shell=True`), request UAC elevation, or inject into user's personal browser profile by default. |

---

## 4. Key Runtime Data Flows

### 4.1 Text & Tool Execution Flow (Through Trusted Main Boundary & Exact Approval Binding)
```mermaid
sequenceDiagram
    actor User
    participant UI as Renderer (COMP-FE-UI)
    participant Bridge as Preload (COMP-FE-BRIDGE)
    participant Main as Electron Main (COMP-FE-MAIN)
    participant API as FastAPI (COMP-BE-API)
    participant Agent as Agent Engine (COMP-BE-AGENT)
    participant Policy as Policy Engine (COMP-SEC-POLICY)
    participant AI as AI Adapter (Gemini)
    participant Exec as Tool Executor (Playwright/FS)
    participant DB as SQLite + Audit

    User->>UI: "Downloads mein jo invoice PDFs hain unka summary banao"
    UI->>Bridge: conversations.sendTurn(convId, content)
    Bridge->>Main: IPC conversations:sendTurn (validated origin & payload)
    Main->>API: POST /api/v1/conversations/{id}/turns (Bearer Token in Main)
    API->>DB: Save user message + query FTS5 memories
    API->>AI: Stream prompt + scoped tool schemas + memory context
    AI-->>Agent: Proposed Plan + ToolCall(fs.list_dir, path=".../Downloads")
    Agent->>Policy: Check RiskTier + Path Containment
    Policy-->>Agent: Tier 2 (if write/ungranted) -> Create single-use action_approvals(args_sha256)
    Agent->>Main: WS event task.approval_required (approval_id, args_sha256, preview)
    Main->>UI: Scoped IPC event tasks:onEvent (no token/internal URL)
    User->>UI: Clicks "Approve"
    UI->>Main: IPC tasks:submitApproval(taskId, approvalId, stepId, argsSha256, 'approve_once')
    Main->>API: POST /api/v1/tasks/{id}/approve (Bearer Token in Main)
    Policy->>DB: Atomic verify & consume approval_id + args_sha256 match
    Agent->>Exec: Execute fs.list_dir + doc.extract_pdf
    Exec-->>Agent: Bounded sanitized text (tagged untrusted_content)
    Agent->>DB: Write append-only audit_logs entry
    Agent->>AI: Tool observation -> Generate verified summary
    AI-->>Main: SSE token deltas + citations
    Main-->>UI: Scoped IPC stream chunks (turnId)
```

### 4.2 Voice Interaction Flow (Push-to-Talk & Barge-In Through Main Bridge)
1. User presses/holds Push-to-Talk; `COMP-FE-UI` captures mic audio via Web Audio API (`16 kHz, mono, 16-bit PCM`) and calls `window.jarvisDesktop.voice.startSession(...)`.
2. `COMP-FE-MAIN` validates the request and opens an authenticated WebSocket (`WS /api/v1/ws/voice`, `Authorization: Bearer <session_token>`) to `COMP-BE-API`.
3. Renderer sends bounded PCM `ArrayBuffer` chunks through `COMP-FE-BRIDGE` (`voice:sendAudioChunk`) -> `COMP-FE-MAIN` -> FastAPI `COMP-BE-ORCH` -> Gemini Live API (`VoiceProvider`).
4. Server transcripts, assistant text deltas, and audio output chunks flow back over the authenticated Main-held WebSocket and are forwarded to Renderer via scoped IPC events (`voice:onEvent`).
5. Clicking **Stop** or pressing `Esc` immediately stops Renderer Web Audio playback and sends `voice:cancel(sessionId)` to Main, which emits `voice.cancel` on the backend WebSocket and aborts the active Live API turn—without exposing credentials or WebSocket URLs to the Renderer.

---

## 5. Failure Domains & Sidecar Lifecycle

| Failure Scenario | Impacted Component | Detection | Recovery Behavior |
| :--- | :--- | :--- | :--- |
| **Python Sidecar Crash** | `COMP-BE-*` | Electron Main `child.on('exit')` + failed `/api/v1/health` heartbeat | Main displays non-blocking *"Reconnecting JARVIS Core..."* status via `system:onBackendState`, rotates/reuses sidecar token cleanly on restart (max 3 restarts in 60s), reconnects WS event stream, and reloads task state from SQLite. |
| **Main <-> Backend WS Drop** | `COMP-FE-MAIN` | WebSocket `close` / `error` / heartbeat pong miss | Main reconnects `WS /api/v1/ws/events` with exponential backoff (`1s`, `2s`, `5s`, max `10s`) while sidecar is alive; active voice session transitions cleanly to `error` (`retryable: true`) and prompts user to retry. |
| **Gemini API 429 / 5xx / Network Drop** | `COMP-AI-ADAPT` | HTTP status / WS timeout / OS offline event | Transient errors retry up to 2x with jitter; persistent failure switches UI banner to **Offline Mode**; local history, FTS5 memory search, and deterministic app launcher remain usable. |
| **Playwright Page Hang / Crash** | `COMP-AUTO-EXEC` | Per-step timeout (`60s`) or browser disconnect event | Terminate orphaned Chromium PID, transition task via `recovering` or `failed`, preserve prior state, offer user *"Retry Step"* or *"Abort Task"*. |
| **User Presses Kill Switch (`Esc` / Stop)** | `COMP-BE-AGENT` | Scoped IPC abort -> `POST /tasks/{id}/abort` + `asyncio.Event` | Immediately halt next tool step, abort active Playwright navigation/AI stream, transition task to `aborted`, log `task_abort` in `audit_logs`. |
| **Renderer Unresponsive** | `COMP-FE-UI` | Electron `render-process-gone` event | Reload renderer cleanly; Main preserves backend state or cleanly cancels dangling UI-owned voice capture. |

---

## 6. Deployment & Directory Topology (Conceptual Blueprint)

```text
JARVIS/ (Future Implementation Layout — Phase 2+)
├── apps/
│   ├── desktop/                 # Electron Main, Preload, React/TS Renderer, Electron Builder config
│   └── backend/                 # Python FastAPI sidecar, Agent, Tools, SQLite migrations, Pytest
├── docs/                        # Phase 1 Blueprint (Current Deliverable)
├── tests/
│   └── e2e/                     # Playwright Desktop/UI E2E harness
└── .github/workflows/           # CI pipelines (lint, typecheck, unit, E2E, packaging)
```
