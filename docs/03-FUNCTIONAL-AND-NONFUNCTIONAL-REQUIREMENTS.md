# 03 — Functional & Non-Functional Requirements

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-03` |
| **Version** | `1.1.0-phase1-audited` |
| **Priority Scale** | `P0` = MVP must-have (`MVP`), `P1` = Commercial `v1.0` must-have (`v1.0`), `P2` = Post-v1.0 / optional (`v1.1+`) |
| **Verification Tag** | `[ASSUMPTION - NEEDS VALIDATION]` marks quantitative targets requiring Phase 3–11 benchmarking |

> [!NOTE]
> **Priority-to-Release Invariant (Audited):** Every requirement strictly adheres to: `P0 -> MVP`, `P1 -> v1.0`, `P2 -> v1.1+`. Conflicts identified during Phase 1 audit (`FR-005`, `FR-016`, `FR-024`, `FR-025`, split `FR-046`/`FR-054`, and `NFR-041`/`NFR-042`) are resolved below with rationale recorded in [PHASE-1-AUDIT-REPORT.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/PHASE-1-AUDIT-REPORT.md).

---

## 1. Functional Requirements (`FR`)

### 1.1 Conversation & Multilingual Core (`UC-01`)

| ID | Requirement | Priority | Release | Linked UC | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FR-001` | Support multi-turn text conversations in English, Hindi (Devanagari & Romanized), and Hinglish code-switching within a single thread. | P0 | MVP | `UC-01` | Multilingual evaluation suite + manual QA |
| `FR-002` | Stream AI responses incrementally to the UI with Markdown, code blocks, lists, and tables. | P0 | MVP | `UC-01` | Vitest + Playwright E2E UI test |
| `FR-003` | Allow users to configure preferred reply language/style (`Auto-match`, `English`, `Hinglish`, `Hindi`). | P0 | MVP | `UC-01` | Integration test verifying system prompt injection |
| `FR-004` | Persist conversations locally and support create, rename, search, archive, and permanent delete. | P0 | MVP | `UC-01` | Pytest DB CRUD tests + UI E2E |
| `FR-005` | Support Incognito / Ephemeral Chat mode as a purely in-memory session where messages and memories are never persisted to SQLite (`v1.0`; MVP uses chat deletion + `Manual Only` memory mode). | P1 | v1.0 | `UC-01`, `UC-03` | Pytest asserting zero DB rows persisted in `conversations`/`messages`/`memory_items` |
| `FR-006` | Display inline citations/source badges when answers reference local files, saved memories, or visited web pages. | P0 | MVP | `UC-01`, `UC-04` | UI rendering & contract schema test |

### 1.2 Voice Interaction (`UC-02`)

| ID | Requirement | Priority | Release | Linked UC | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FR-010` | Provide Push-to-Talk (PTT) voice input via UI button and configurable keyboard shortcut. | P0 | MVP | `UC-02` | E2E mock audio stream test + manual mic QA |
| `FR-011` | Display live or near-real-time transcript of user speech (including Hinglish) before/alongside response generation. | P0 | MVP | `UC-02` | WebSocket event contract test |
| `FR-012` | Stream spoken TTS responses through Gemini Live API (or configured `VoiceProvider`) with mute/stop/replay controls. | P0 | MVP | `UC-02` | Mock `VoiceProvider` streaming test |
| `FR-013` | Support immediate voice barge-in / cancellation via Stop button, `Esc`, or voice interruption (in hands-free mode). | P0 | MVP | `UC-02` | Cancellation latency & state reset test |
| `FR-014` | Display a persistent, unmistakable Microphone Active indicator whenever audio capture is open; close audio device immediately when idle. | P0 | MVP | `UC-02` | Hardware device release & UI state test |
| `FR-015` | Support optional hands-free Wake-Word / VAD voice activation (disabled by default, opt-in in Settings). | P1 | v1.0 | `UC-02` | Audio false-trigger & RAM benchmark test |
| `FR-016` | Allow user selection of input microphone and output speaker devices from Windows audio endpoints (required in MVP so PTT works reliably on multi-mic/headset Windows laptops). | P0 | MVP | `UC-02` | Device enumeration UI & audio routing test |

### 1.3 Long-Term Memory (`UC-03`)

| ID | Requirement | Priority | Release | Linked UC | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FR-020` | Store structured long-term memories locally in SQLite with FTS5 full-text indexing (`preference`, `fact`, `workflow`, `alias`). | P0 | MVP | `UC-03` | Pytest schema + FTS5 query tests |
| `FR-021` | Normalize Hinglish/Roman-Hindi query and memory tokens during indexing/retrieval to improve cross-script recall. | P0 | MVP | `UC-03` | Hinglish recall unit test suite |
| `FR-022` | Support three configurable memory capture modes: `Ask Before Saving` (default), `Auto-Save Preferences`, and `Manual Only`. | P0 | MVP | `UC-03` | Policy unit tests + UI approval flow |
| `FR-023` | Provide a Memory Inspector UI to search, filter, edit, pin, export (JSON/MD), and delete individual or all memories. | P0 | MVP | `UC-03` | E2E UI + DB deletion verification |
| `FR-024` | Automatically detect conflicting facts/preferences and prompt or supersede older memory entries with auditability rather than silently duplicating (MVP uses manual Memory Inspector edits). | P1 | v1.0 | `UC-03` | Pytest conflict-resolution test |
| `FR-025` | Enable hybrid semantic vector retrieval alongside FTS5 if Phase 8 evaluation benchmarks prove recall need within the 8 GB RAM budget. | P2 | v1.1+ | `UC-03` | Benchmark gate against `ADR-004` criteria |

### 1.4 Agent Lifecycle & Tool Execution (`UC-04`, `UC-05`, `UC-08`)

| ID | Requirement | Priority | Release | Linked UC | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FR-030` | Execute multi-step tasks via an explicit persisted state machine: `planning -> awaiting_approval -> executing -> awaiting_human_handoff -> observing -> verifying -> recovering -> completed/failed/aborted`. | P0 | MVP | `UC-08` | State machine unit & integration tests |
| `FR-031` | Classify every tool invocation into Risk Tiers (`Tier 0 Read`, `Tier 1 Low`, `Tier 2 Modify`, `Tier 3 High/External/Destructive`). | P0 | MVP | `UC-08` | Policy engine unit tests (100% coverage) |
| `FR-032` | Require explicit user approval in the UI before executing any `Tier 2` or `Tier 3` action, bound to a single-use `approval_id` + exact `args_sha256`; `Tier 3` actions must never be globally auto-approved. | P0 | MVP | `UC-08` | Security bypass, tampered-args & UI gate E2E tests |
| `FR-033` | Provide a real-time Task Panel showing planned steps, active tool parameters, status, and a global **Stop / Kill Switch** (`Esc` or button). | P0 | MVP | `UC-08` | Cancellation propagation integration test |
| `FR-034` | Bound every agent task with maximum step count, per-tool timeout, and total execution timeout to prevent infinite loops. | P0 | MVP | `UC-08` | Simulated loop / timeout Pytest |
| `FR-035` | Enforce strict JSON/Pydantic schema validation (`extra='forbid'`) on all AI-proposed tool arguments; reject malformed or out-of-scope arguments before execution. | P0 | MVP | `UC-08` | Adversarial tool-call fuzz tests |

### 1.5 Browser, Windows Desktop & Document Automation (`UC-04`, `UC-05`, `UC-06`, `UC-07`)

| ID | Requirement | Priority | Release | Linked UC | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FR-040` | Automate web tasks via Playwright using an isolated JARVIS browser profile (separate from user's personal Chrome/Edge profile by default). | P0 | MVP | `UC-04` | Browser launch profile path assertion test |
| `FR-041` | Treat extracted webpage, PDF, file, and external message content as untrusted data with structural delimiters, output truncation/sanitization, and independent backend policy validation (delimiters alone are not a complete prompt-injection defense). | P0 | MVP | `UC-04` | Prompt-injection defense-in-depth fixtures |
| `FR-042` | Pause execution and request Human Handoff whenever login credentials, OTP/2FA, CAPTCHA, or payment steps are encountered. | P0 | MVP | `UC-04`, `UC-08` | Automated handoff trigger test |
| `FR-043` | Allow scoped file read/list/create/edit operations strictly within user-approved workspace folders, blocking path traversal (`..`, symlinks/junctions outside root). | P0 | MVP | `UC-05` | Path-traversal security unit tests |
| `FR-044` | Route any approved file deletion strictly to the Windows Recycle Bin (never permanent `unlink` by default). | P0 | MVP | `UC-05` | File tool integration test |
| `FR-045` | Launch installed/allowlisted Windows applications and focus windows without requiring Administrator elevation. | P0 | MVP | `UC-05` | Windows app launcher test |
| `FR-046` | Support extracting text and summarizing `.txt`, `.md`, `.csv`, and `.pdf` files using permissive-licensed parsers (`pypdf`/`pdfplumber`). | P0 | MVP | `UC-06` | Document parser fixture tests |
| `FR-047` | Support Windows UI Automation (`pywinauto` / UIA) interactions on standard non-elevated desktop apps with per-app consent. | P1 | v1.0 | `UC-05` | UIA test harness against Notepad/Calculator |
| `FR-048` | Gate `PyAutoGUI` coordinate fallback behind explicit opt-in, foreground window verification, and disabled-by-default setting. | P1 | v1.0 | `UC-05` | Policy enforcement & bounds check test |
| `FR-049` | Provide a scoped Third-Party Integration Connector framework (OAuth 2.0 PKCE + DPAPI tokens) starting with Calendar/Email/Notion connectors. | P1 | v1.0 | `UC-07` | Mock OAuth connector integration tests |
| `FR-054` | Support reading and generating formatted `.docx` and `.xlsx` productivity documents inside granted workspaces. | P1 | v1.0 | `UC-06` | Office document fixture tests |

### 1.6 Onboarding, Settings, Offline & Diagnostics (`UC-09`, `UC-10`)

| ID | Requirement | Priority | Release | Linked UC | Verification Method |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FR-050` | Provide a guided First-Run Onboarding flow covering privacy/cloud disclosure, language, microphone check, folder scope, and AI provider setup. | P0 | MVP | `UC-10` | E2E Playwright onboarding test |
| `FR-051` | Detect offline network state, notify the user clearly, and keep chat history, local FTS5 memory search, and deterministic app launching operational. | P0 | MVP | `UC-09` | Network-offline simulation E2E test |
| `FR-052` | Record all tool executions, approval decisions, policy blocks, and configuration changes in a queryable local append-only Audit Log UI (`audit_logs`). | P0 | MVP | `UC-08` | Audit log trigger/UI filter tests |
| `FR-053` | Support exporting a redacted Diagnostics Bundle (stripping API keys, tokens, and PII) for troubleshooting. | P1 | v1.0 | `UC-10` | Redaction unit test verifying zero secret leaks |

---

## 2. Non-Functional Requirements (`NFR`)

> [!IMPORTANT]
> Quantitative targets marked `[ASSUMPTION - NEEDS VALIDATION]` are provisional engineering budgets that must be benchmarked on a physical 8 GB RAM Windows 10/11 reference machine during Phases 3, 7, and 10.

### 2.1 Performance & Resource Budgets (8 GB RAM Baseline)

| ID | Requirement | Target / Specification | Priority | Release | Validation Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `NFR-001` | **Idle Memory Footprint:** Combined Electron + Python backend RAM on 8 GB Windows 10/11 when minimized/idle (no active Playwright browser). | `<= 400 MB` target (`<= 500 MB` hard ceiling) | P0 | MVP | `[ASSUMPTION - NEEDS VALIDATION]` |
| `NFR-002` | **Active Task Memory Footprint:** Combined footprint during chat + document parsing + 1 Playwright page. | `<= 950 MB` combined | P0 | MVP | `[ASSUMPTION - NEEDS VALIDATION]` |
| `NFR-003` | **Cold App Startup Time:** Time from launch to interactive chat window on SSD-equipped 8 GB machine. | `<= 4.0 seconds` P50, `<= 6.5 seconds` P95 | P1 | v1.0 | `[ASSUMPTION - NEEDS VALIDATION]` |
| `NFR-004` | **Voice Turn Latency:** End of Push-to-Talk speech to first streamed audio/text token over standard broadband (50+ Mbps). | `<= 1.5s` P50, `<= 2.8s` P95 (depends on Gemini Live API RTT) | P1 | v1.0 | `[ASSUMPTION - NEEDS VALIDATION]` |
| `NFR-005` | **Local Memory Query Latency:** SQLite + FTS5 retrieval across 10,000 memory rows. | `<= 50 ms` P95 | P0 | MVP | `[ASSUMPTION - NEEDS VALIDATION]` |
| `NFR-006` | **UI Frame Budget & Low-Spec Mode:** UI remains responsive (`>= 60 fps` interactions; `0` main-thread freezes `> 100 ms`). Automatically offer or default to 2D visualizer when `<= 8 GB` RAM or `prefers-reduced-motion` is active. | Zero UI stalls during backend AI/UIA execution | P0 | MVP | `[ASSUMPTION - NEEDS VALIDATION]` |

### 2.2 Security & Privacy

| ID | Requirement | Target / Specification | Priority | Release |
| :--- | :--- | :--- | :--- | :--- |
| `NFR-010` | **Renderer Isolation:** Electron renderer runs with `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, and strict Content Security Policy (CSP). | Zero direct Node/FS/Python access from renderer | P0 | MVP |
| `NFR-011` | **Authenticated Local Backend (Token Held Exclusively in Main):** Backend binds strictly to `127.0.0.1` on an ephemeral port and requires a per-launch `>= 256-bit` bearer token held exclusively by Electron Main (`COMP-FE-MAIN`) and never exposed to the Renderer. | Reject all unauthenticated, wrong-Host, or non-loopback requests | P0 | MVP |
| `NFR-012` | **Secrets Storage & Context Minimization:** API keys and OAuth tokens are encrypted at rest via Windows DPAPI (`CurrentUser` scope), never stored in plaintext `.env`, SQLite, logs, or renderer state, and never injected into LLM prompt context. Documented limitation: DPAPI does not defend against same-user malware. | Zero plaintext secrets on disk or in LLM context | P0 | MVP |
| `NFR-013` | **No Arbitrary Execution:** Neither the AI model nor tool wrappers may invoke arbitrary shell commands, dynamic `eval`, or unrestricted filesystem traversal. | Verified by static analysis & security test suite | P0 | MVP |
| `NFR-014` | **Cloud Data Disclosure:** Users must be explicitly informed before onboarding completion which data leaves the device (prompts, audio, selected file excerpts, web snippets) to the configured AI provider. | Mandatory onboarding acknowledgment + Settings privacy summary | P0 | MVP |
| `NFR-015` | **Data Retention & Erasure:** Users can configure chat/audit retention (e.g., 30/90/unlimited days) and execute a 1-click "Delete All Local Data" wipe. | Complete SQLite vacuum + profile cleanup | P0 | MVP |
| `NFR-016` | **Strict Preload IPC Boundary:** Preload exposes only narrowly scoped, typed domain methods on `window.jarvisDesktop`; zero generic HTTP proxy, raw `ipcRenderer`, or raw backend port/URL exposure, with Main-side `senderFrame` origin checks. | Static & runtime Preload API audit | P0 | MVP |
| `NFR-017` | **Single-Use Exact Approval Binding:** Every `Tier 2`/`Tier 3` approval binds cryptographically (`args_sha256`) to one `(step_id, tool_name, canonical_args)` record, expires after timeout, and is atomically consumed before execution. | Tampered/replayed approval test suite | P0 | MVP |

### 2.3 Reliability, Fault Tolerance & Recovery

| ID | Requirement | Target / Specification | Priority | Release |
| :--- | :--- | :--- | :--- | :--- |
| `NFR-020` | **Backend Sidecar Supervision:** Electron Main supervises the Python FastAPI process, detects crashes, auto-restarts up to 3 times with backoff, and surfaces a clear recovery UI if unrecoverable. | Zero silent hangs on backend crash | P0 | MVP |
| `NFR-021` | **SQLite Durability:** Database runs in `WAL` mode with `PRAGMA foreign_keys = ON` and transactional writes to prevent corruption on unexpected power loss. | Crash-recovery test verified | P0 | MVP |
| `NFR-022` | **Bounded Retries & Timeouts:** Cloud AI calls use exponential backoff with jitter on transient `429`/`503` errors (max 2 retries for interactive turns) and hard timeouts (`30s` text turn, `60s` tool step). | No hung UI waiting states | P0 | MVP |
| `NFR-023` | **Clean Shutdown:** Closing JARVIS cleanly terminates child Playwright browser instances, stops audio capture, flushes SQLite WAL, and exits the Python sidecar within `3s`. | Zero orphan `python.exe` / `chromium.exe` processes | P0 | MVP |

### 2.4 Accessibility, Localization & Usability

| ID | Requirement | Target / Specification | Priority | Release |
| :--- | :--- | :--- | :--- | :--- |
| `NFR-030` | **Accessibility Compliance:** Conform to **WCAG 2.1 Level AA** targets for core screens: full keyboard navigation, visible focus rings, ARIA roles/live regions for streaming chat and approval cards, and `>= 4.5:1` text contrast. | Automated axe-core checks + keyboard-only walkthrough | P0 | MVP |
| `NFR-031` | **Motion & DPI Scaling:** Respect Windows `prefers-reduced-motion` (disabling Framer Motion parallax and Three.js animations) and scale cleanly at `100%`, `125%`, `150%`, and `200%` Windows DPI. | Visual & Playwright viewport tests across DPI scales | P0 | MVP |
| `NFR-032` | **UI Localization:** Support English UI in MVP with externalized i18n string bundles ready for Hindi UI localization in v1.0 (while conversational Hindi/Hinglish works in MVP). | Zero hardcoded user-facing strings in components | P1 | v1.0 |

### 2.5 Maintainability, Extensibility & Portability

| ID | Requirement | Target / Specification | Priority | Release |
| :--- | :--- | :--- | :--- | :--- |
| `NFR-040` | **AI Provider Swappability:** Replacing Gemini with another LLM or Voice provider requires implementing only the `LLMProvider` / `VoiceProvider` adapter interface without modifying UI, DB, or Agent Planner logic. | Proven via a working `MockProvider` + second reference adapter test | P0 | MVP |
| `NFR-041` | **Authenticode Code Signing:** Public Windows builds (installer, Electron EXE, and PyInstaller binaries) must be Authenticode-signed prior to public Beta/`v1.0` distribution. | Verified in Phase 10 release checklist | P1 | v1.0 |
| `NFR-042` | **Versioned Schema Migrations:** Database evolution must use forward-only versioned SQL migrations (`schema_migrations` / Alembic) with automatic pre-migration backup. | Verified in Phase 2 migration tests | P0 | MVP |
