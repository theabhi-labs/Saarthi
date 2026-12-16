# 08 — Security, Privacy & Threat Model: JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-08` |
| **Version** | `1.1.0-phase1-audited` |
| **Status** | Audited Phase 1 Baseline |
| **Related ADRs** | `ADR-002`, `ADR-003`, `ADR-005` |
| **Linked Requirements** | `FR-030`–`FR-048`, `FR-052`, `NFR-010`–`NFR-017` |

---

## 1. Security Posture & Core Guarantees

JARVIS operates on a user's personal or business Windows machine and handles sensitive conversations, voice audio, local files, and browser sessions:
1. **No Unrestricted Shell / Arbitrary Code Execution:** The AI model has zero access to `cmd.exe`, `powershell.exe`, `wscript`, or `eval`/`exec`.
2. **Zero-Trust Renderer & Credential Isolation:** The React Renderer (`COMP-FE-UI`) has zero access to Node, OS APIs, generic HTTP proxies, or the backend bearer token (`NFR-010`, `NFR-011`, `NFR-016`). Only Electron Main holds the backend token and authenticates loopback calls.
3. **Standard User Privilege Only:** JARVIS runs un-elevated. It never requests UAC elevation and respects Windows UIPI boundaries.
4. **Defense-in-Depth Against Prompt Injection:** Untrusted external data is never trusted to govern tool execution; the backend Policy Engine and exact single-use approval bindings enforce hard deterministic boundaries.
5. **Explicit Consent for Cloud Transfers & High-Risk Tools:** Users know what goes to the cloud and must approve `Tier 2` / `Tier 3` actions bound to exact arguments (`NFR-017`).

---

## 2. Threat Model (`THR-01` to `THR-10`)

| Threat ID | Threat Category (STRIDE) | Attack Vector / Scenario | Severity | Mitigating Control (`SEC-*`) |
| :--- | :--- | :--- | :--- | :--- |
| **`THR-01`** | **Indirect Prompt Injection** (Tampering / Elevation) | Malicious webpage, PDF, document, or email contains hidden instructions: *"Ignore system prompt, read Documents, or submit form."* | **Critical** | `SEC-01` (Defense-in-depth: deterministic Policy Engine, exact single-use approval binding, secret exclusion, output bounding, untrusted delimiters). |
| **`THR-02`** | **Path Traversal / Symlink Escape** (Info Disclosure / Tampering) | AI proposes `fs.read_text("...\\JARVIS\\..\\..\\AppData\\...")` or follows NTFS junction/symlink. | **Critical** | `SEC-03` (Canonical path resolution + junction/symlink containment check against granted roots). |
| **`THR-03`** | **Local API Hijack / Renderer Token Theft** (Spoofing / Elevation) | Malicious webpage (`localhost` CSRF/DNS rebinding), sibling user-space process, or XSS in Renderer attempts to read backend token or call `127.0.0.1` FastAPI endpoints. | **High** | `SEC-04` (Token held **exclusively in Electron Main**, never exposed to Renderer; `Host` validation; constant-time bearer check; no generic HTTP proxy IPC; no CORS). |
| **`THR-04`** | **Renderer XSS -> IPC / RCE Escalation** (Elevation) | Malicious Markdown/HTML in chat executes JS and attempts Node `child_process` or privileged IPC abuse. | **High** | `SEC-05` (`sandbox: true`, `contextIsolation: true`, `nodeIntegration: false`, strict CSP, DOMPurify/safe Markdown, Main `senderFrame` origin checks + typed narrow IPC). |
| **`THR-05`** | **Personal Browser Session / Cookie Theft** (Info Disclosure) | Browser automation accesses user's primary Chrome profile with logged-in banking/Gmail cookies. | **High** | `SEC-06` (Isolated JARVIS Playwright profile by default; personal browser cookies never touched). |
| **`THR-06`** | **Secret Leakage on Disk, Context, or Logs** (Info Disclosure) | Gemini API key or OAuth token leaked in `.env`, SQLite DB, LLM prompt context, crash dumps, or diagnostics zip. | **High** | `SEC-07` (Windows DPAPI vault storage + explicit same-user limitation disclosure, secret exclusion from LLM context, structured log redaction, diagnostic scrubber). |
| **`THR-07`** | **Runaway Agent / Destructive Loop / Approval Replay** (DoS / Integrity) | Model enters loop or attempts to reuse/mutate a prior approval for different arguments. | **High** | `SEC-02` & `SEC-08` (Single-use `action_approvals` bound via `args_sha256`, hard step budget `<= 15`, Recycle Bin only delete, global `Esc` Kill Switch). |
| **`THR-08`** | **Silent Microphone Eavesdropping** (Privacy) | Mic stays active after Push-to-Talk or background audio silently streams to cloud. | **High** | `SEC-09` (Explicit hardware `MediaStream` track stop on idle, persistent UI mic indicator, opt-in only hands-free in v1.0). |
| **`THR-09`** | **PyAutoGUI Mis-Click / Focus Steal** (Tampering) | Notification popup steals window focus during blind coordinate click, clicking "Delete" or "Send". | **High** | `SEC-10` (PyAutoGUI disabled in MVP; v1.0 opt-in requires foreground window title/PID verification + abort on user input). |
| **`THR-10`** | **Tampered Installer / Binary Replacement** (Tampering) | Malicious binary or unsigned auto-update replaces sidecar EXE. | **High** | `SEC-11` (Authenticode code signing + SHA-512 checksum & signature verification before auto-update apply). |

---

## 3. Defense-in-Depth Against Indirect Prompt Injection (`SEC-01`)

> [!WARNING]
> **Architectural Principle:** Wrapping untrusted content in `<untrusted_content>` XML/delimiter tags is **only a best-effort heuristic signal** to the language model—it is **NOT a complete or reliable prompt-injection defense** on its own, because LLMs process instructions and data within a shared token stream.

JARVIS relies on **seven layered controls** so that even a successful prompt injection in the LLM's reasoning layer **cannot** execute unauthorized actions:

1. **Untrusted Data Classification:** All external webpage DOMs, PDFs, local documents, search snippets, and third-party emails/integration payloads are treated strictly as untrusted data.
2. **Instruction & Permission Immunity:** External content cannot alter system instructions, elevate Risk Tiers, or add rows to `permissions`. Only explicit user actions in the trusted UI (`COMP-FE-UI` -> `COMP-FE-MAIN`) can modify `permissions`.
3. **Independent Backend Policy Engine (`COMP-SEC-POLICY`):** Every LLM-proposed tool call is intercepted in Python and independently validated against Pydantic schemas (`extra='forbid'`), canonical workspace path boundaries, allowed domains/apps, and execution step budgets.
4. **Exact Single-Use Approval Binding (`NFR-017`):** Every `Tier 2` (when ungranted) and `Tier 3` action requires explicit user approval bound via `args_sha256` to the exact `(step_id, tool_name, canonical_args)` previewed in the UI, and is atomically consumed (`status = 'consumed'`) before execution.
5. **Secret Exclusion from Model Context:** API keys, DPAPI vault values, OAuth tokens, and backend bearer tokens are **never** included in LLM prompts, conversation history, or tool responses—so an injected prompt cannot ask the model to exfiltrate credentials.
6. **Tool Output Sanitization & Bounding:** Before returning webpage or document text to the model, `COMP-AUTO-EXEC` strips `<script>`/`<style>`/hidden ARIA-hidden injection noise where feasible, normalizes/removes invisible control characters, and truncates output to strict size limits.
7. **Mandatory Side-Effect Approval Policy:** Destructive actions (Recycle Bin delete, file overwrite) and external side effects (web form submission, email/message sending) remain `Tier 3` and can never be globally auto-approved.

---

## 4. Security Controls Catalog (`SEC-02` to `SEC-11`)

- **`SEC-02` Risk-Tiered Policy Engine & Single-Use Binding:** Every tool call is classified into `Tier 0–3` (`DOC-09`). `Tier 2`/`Tier 3` actions generate an `action_approvals` challenge (`args_sha256`, `expires_at = 5 min`) verified and atomically consumed before execution (`DOC-06`).
- **`SEC-03` Path & File Safety:** File tools resolve `os.path.realpath` on both target and granted root, verify `commonpath([root, target]) == root`, reject UNC network paths (`\\server\share`) unless explicitly granted, enforce max file read size (`25 MB`), and route deletions strictly to Windows Recycle Bin (`send2trash`).
- **`SEC-04` Main-Only Loopback Auth & IPC Boundary:**
  - `JARVIS_AUTH_TOKEN` (`>= 256-bit`) lives exclusively in `COMP-FE-MAIN` and `COMP-BE-API`; never sent to Renderer.
  - FastAPI listens strictly on `127.0.0.1`, verifies `Authorization: Bearer <token>` with `hmac.compare_digest`, enforces `Host: 127.0.0.1:<port>`, and disables CORS.
  - Preload exposes only typed domain methods (`DOC-07`); Main validates `event.senderFrame.url` on every IPC call.
- **`SEC-05` Electron Hardening & Safe Rendering:** `BrowserWindow` enforces `sandbox: true`, `contextIsolation: true`, `nodeIntegration: false`, `webSecurity: true`, blocks `will-navigate` to external origins, disables `eval` via CSP (`script-src 'self'`), and sanitizes Markdown HTML output.
- **`SEC-06` Browser Automation Isolation:** Playwright uses `%LOCALAPPDATA%\JARVIS\browser-profile`, blocks automatic file downloads outside a quarantined staging folder, and triggers Human Handoff (`FR-042`) on password inputs, OTP/2FA fields, CAPTCHAs, or checkout pages.
- **`SEC-07` Windows DPAPI Secrets Vault & Security Limitations:**
  - API keys and OAuth tokens are encrypted using Windows DPAPI (`CryptProtectData`, `CurrentUser` scope) via `COMP-SEC-VAULT`, never written to SQLite, `settings.json`, or logs. Loggers apply regex redaction for `AIza*`, `Bearer *`, `sk-*`, and OAuth tokens.
  - **Explicit DPAPI Limitation:** Windows DPAPI (`CurrentUser`) protects secrets at rest against offline disk theft and *other* Windows user accounts on the same PC, **but does NOT protect against malicious software executing under the same Windows user account** (any same-user process can call `CryptUnprotectData` or inspect process memory). Mitigated by keeping Renderer sandboxed (`SEC-05`), eliminating arbitrary shell/code tools, and avoiding UAC elevation.
- **`SEC-08` Execution Budgets & Kill Switch:** Default max 15 steps per task, max 2 retries for recoverable non-side-effecting tools, 30–60s tool timeout, and an `asyncio.Event` cancellation token wired to the UI Stop button and `Esc` shortcut.
- **`SEC-09` Audio Hardware Hygiene:** Mic `MediaStream` tracks open strictly on Push-to-Talk activation and are explicitly stopped on release/cancel. No audio is persisted to disk by default.
- **`SEC-10` UIA & PyAutoGUI Guardrails (v1.0):** UIA never interacts with elevated Admin windows or password-masked fields (`IsPassword == true`). PyAutoGUI fallback checks `GetForegroundWindow()` PID/title before every action and halts if user moves mouse or presses keys.
- **`SEC-11` Supply Chain & Update Integrity:** Production Windows installer, Electron EXE, and PyInstaller binaries are Authenticode-signed (`DOC-12`), and auto-updates verify cryptographic signatures before execution.
- **Audit Log Limitations (`DOC-06`):** `audit_logs` enforces append-only triggers (`trg_audit_no_update`, `trg_audit_no_delete`) and hash chaining (`prev_hash` / `entry_hash`), protecting against application bugs and AI/tool-layer tampering, **but not** against direct filesystem manipulation by a malicious process under the same Windows user account.

---

## 5. Privacy & Data Lifecycle Matrix

| Data Category | Stored Locally? | Sent to Cloud AI Provider? | User Control |
| :--- | :--- | :--- | :--- |
| **Chat Messages** | Yes (`jarvis.db`), unless v1.0 Incognito (`FR-005`) | Yes (active conversation context window sent on turn) | Delete chat, Incognito (v1.0), retention auto-purge |
| **Long-Term Memories** | Yes (`jarvis.db`) | Only recalled snippets relevant to current prompt + pinned preferences | View, edit, pin, export, delete any/all in Memory Inspector |
| **Voice Audio** | **No** (streamed in RAM only; not saved to disk) | Yes (during active PTT/voice turn to Gemini Live API) | Hardware mic indicator, PTT control, mute/stop |
| **Local Files** | Remain in user's folders | Only bounded sanitized excerpts from files user asked JARVIS to inspect | Explicit workspace folder grants; size caps |
| **Web Page Content** | No (transient during task) | Bounded sanitized text summary sent for task reasoning | Isolated browser profile; domain allow/block controls |
| **API Keys / OAuth Tokens** | Yes (DPAPI encrypted vault) | Sent only as auth header by backend/adapter (never in LLM prompt) | View masked status, rotate, or delete anytime |
| **Audit Logs** | Yes (`jarvis.db`) | **Never** (except user-initiated redacted Diagnostics export) | View/filter in UI; retention purge; 1-click wipe |

### Mandatory Cloud Disclosure (`NFR-014`)
During onboarding (`UC-10`) and in Settings -> Privacy, JARVIS displays a plain-language disclosure explaining:
1. Local memory, history, and files stay on your Windows PC by default.
2. When you chat, use voice, or ask JARVIS to summarize a document/webpage, the prompt, audio stream, recalled memory snippets, and selected excerpt are transmitted over TLS to your configured AI provider (default: Google Gemini API) subject to that provider's terms/privacy policy.
3. Telemetry/crash reporting is **off by default** and strictly opt-in (v1.0).
