# 02 — Product Requirements Document (PRD): JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-02` |
| **Version** | `1.1.0-phase1-audited` |
| **Status** | Audited Phase 1 Baseline |
| **Parent Document** | [01-PRODUCT-VISION.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/01-PRODUCT-VISION.md) |

---

## 1. Product Scope & Release Phasing

To avoid building an unshippable monolith while maintaining commercial quality, JARVIS is partitioned into **MVP (Milestone v0.5)**, **Public Commercial Release (v1.0)**, **Post-v1.0 Expansion (v1.1+)**, and **Explicit Out-of-Scope**.

### 1.1 MVP Scope (Target: End of Phase 7)
The MVP delivers a complete, usable, safe, and testable Windows 10/11 desktop assistant with:
1. **Desktop Shell & Experience:** System tray presence, global toggle hotkey (configurable), chat workspace, live task/execution sidebar, dark/light themes, reduced-motion mode, and optional lightweight visual orb (with 2D fallback).
2. **Multilingual Text & Push-to-Talk Voice:** Natural Hindi, English, and Hinglish text chat plus Push-to-Talk (PTT) voice mode with input/output audio device selection (`FR-016`), powered by Gemini API / Gemini Live API behind an abstract provider layer (`ADR-003`).
3. **Configurable Local Long-Term Memory:** SQLite + FTS5 memory store (`ADR-004`) with Hinglish/Roman-Hindi normalization, automatic memory candidate proposals (or user-configured auto-save), and a Memory Inspector UI (search, filter, edit, pin, delete, export).
4. **Plan-Approve-Execute-Verify Agent Loop:** Structured multi-step task planner with explicit Risk Tiers (Read / Low / Medium / High), interactive Approval Cards for Medium/High actions, real-time step progress, and a prominent global **Stop / Kill Switch**.
5. **Core Safe Tools (MVP Toolset):**
   - **Scoped File Tools:** Read/list/write inside user-explicitly-granted workspace folders (e.g., `Documents/JARVIS` or chosen folders). Destructive delete moves to Recycle Bin only after explicit approval.
   - **App Launcher & Window Focus:** Launch allowlisted or installed Windows applications and bring windows to focus.
   - **Browser Automation (Playwright):** Isolated JARVIS Chromium profile; navigate, search, read page text (treated as untrusted data), extract structured tables, fill form fields in *draft* state. Form submission/login/payment requires explicit user handoff or approval.
   - **Document Reader (MVP):** Plain text, Markdown, CSV, and PDF text extraction (bounded size/page limits).
6. **Security, Privacy & Offline Foundations:** Loopback-authenticated Python backend (token held exclusively in Electron Main), Windows DPAPI secret storage, append-only local audit log (SQLite trigger-enforced with documented user-space limits), clear cloud-transfer privacy notice, and offline mode (history viewing, FTS5 memory search, deterministic local app launch).
7. **Guided Onboarding:** First-run wizard covering language preference, privacy/cloud consent, microphone check, workspace folder selection, and API key / provider setup.

### 1.2 v1.0 Public Commercial Release Scope (Target: End of Phase 10)
Builds on MVP hardening to achieve public consumer readiness:
1. **Optional Hands-Free Voice & Wake-Word:** Opt-in wake-word / continuous VAD voice mode with barge-in cancellation (must pass 8 GB RAM and false-trigger gates).
2. **Windows UI Automation (`pywinauto` / UIA):** Structured control interaction (click named buttons, read visible controls, fill fields) in standard non-elevated Windows desktop apps, with restricted `PyAutoGUI` fallback disabled unless explicitly enabled per task.
3. **Extended Document & Productivity Workflows:** DOCX/XLSX reading & generation (`FR-054`), clipboard workflow helpers, multi-document synthesis.
4. **Third-Party Integrations Framework:** Plugin/connector architecture starting with 2–3 high-value scoped integrations (e.g., Google Calendar, Gmail draft/read, or Notion) using OAuth 2.0 PKCE + DPAPI token storage.
5. **Incognito Sessions & Memory Conflict Resolution:** Purely in-memory Incognito chat sessions (`FR-005`) and automated memory conflict detection/supersession (`FR-024`).
6. **Commercial Packaging & Updates:** Authenticode code-signed Windows installer (NSIS via Electron Builder + PyInstaller), delta/auto-update mechanism with signature verification, crash-report consent dialog, and installer-level Playwright dependency management.
- **Hybrid Memory Evaluation (Phase 8 Gate -> v1.1+ Rollout):** Evaluate adding vector embeddings alongside FTS5 (`ADR-004`) in Phase 8; enable in `v1.1+` (`FR-025`, P2) only if recall benchmarks require it and the 8 GB RAM budget holds.

### 1.3 Post-v1.0 Future Releases (v1.1+)
- Additional AI provider adapters (OpenAI, Anthropic, Azure OpenAI, local Ollama/ONNX for higher-RAM machines).
- User-defined repeatable routines / scheduled workflows (with strict safety ceilings).
- Encrypted optional cloud sync/backup of memories and settings.
- Domain-specific plugin SDK for third-party community extensions (sandboxed).

### 1.4 Explicit Out-of-Scope (Will NOT Be Built in MVP or v1.0)
- **Non-Windows OS Support:** macOS and Linux builds are out of scope; architecture avoids needless Windows lock-in in UI/AI layers, but automation and packaging target Windows 10/11 exclusively.
- **Unrestricted Shell / Arbitrary Code Execution:** The AI model will *never* be granted raw `cmd.exe`, `powershell.exe`, or arbitrary Python `eval`/`exec` access.
- **UAC Elevation / Admin-Mode Automation:** JARVIS will not request Administrator privileges or attempt to automate elevated/system-protected processes (UIPI boundary respected).
- **CAPTCHA / Anti-Bot / DRM Bypass:** JARVIS will pause and hand control to the human user whenever a CAPTCHA, 2FA challenge, or login wall is encountered.
- **Unattended Financial / Irreversible Actions:** No autonomous bank transfers, purchases, permanent file wiping, or bulk email sending without explicit per-action user approval.
- **Heavy Local LLM Bundling:** No 4 GB+ local model downloads or mandatory GPU inference on the 8 GB RAM baseline.

---

## 2. Detailed Feature Requirements by Domain

### 2.1 Conversation & Multilingual Intelligence (`UC-01`)
- Users can converse naturally in English, Hindi (Devanagari or Roman script), and Hinglish (mixed Hindi-English grammar and vocabulary) within the same conversation without toggling a language switch.
- Responses mirror the user's preferred script/tone (configurable in Settings: *Auto-match*, *English*, *Hinglish*, *Hindi Devanagari*).
- Streaming token output with Markdown rendering, code blocks (copyable), structured tables, and inline citations to local files or web sources visited during the task.
- Conversation management: create new chat, rename, search history, archive/delete, and clear context.

### 2.2 Voice Interaction (`UC-02`)
- **Push-to-Talk (MVP):** Hold or toggle mic button / global shortcut; real-time visual audio level indicator; automatic speech-to-text + streaming spoken response.
- **Barge-In / Interruption:** Clicking Stop, pressing `Esc`, or speaking during TTS playback (when hands-free is active in v1.0) immediately halts audio playback and cancels the active voice turn.
- **Voice Controls:** Mute/unmute output, playback speed, voice persona selection (provider-dependent), and real-time live transcript display so users can verify what JARVIS heard—critical for Hinglish accuracy.
- **Mic Privacy Indicator:** Unmistakable visual badge whenever the microphone stream is open; zero background audio recording when voice mode is idle.

### 2.3 Long-Term Memory (`UC-03`)
- **Memory Categories:** `preference` (e.g., *"Reply in short Hinglish bullets"*), `fact` (e.g., *"My college project deadline is May 15"*), `workflow` (e.g., *"Save weekly reports in Documents/Reports"*), `contact_alias` (user-defined).
- **Capture Modes (User-Configurable):**
  1. *Ask before saving (Default for commercial trust)*: JARVIS proposes memory chips at the bottom of a turn for 1-click Save/Dismiss.
  2. *Auto-save non-sensitive preferences*: Automatically stores low-sensitivity preferences with an undo toast.
  3. *Manual only* (MVP) / *Incognito session* (`v1.0`, `FR-005`, purely in-memory): Memory capture paused.
- **Full Transparency & Control:** Dedicated Memory Manager screen to search, filter by category, view source conversation, edit text, pin high-priority memories, or permanently delete.
- **Conflict Resolution (`v1.0`, `FR-024`):** When new information contradicts an existing memory (e.g., city or preference changed), JARVIS surfaces or updates the superseded record rather than storing contradictory duplicates (MVP relies on manual editing/deletion in Memory Inspector).

### 2.4 Agent Task Planning & Execution (`UC-04`, `UC-05`, `UC-08`)
- Every multi-step request transitions through a deterministic, visible lifecycle:
  `Intake -> Plan -> Risk Classification -> Permission Gate -> Execute -> Observe -> Verify -> Report (or Recover)`.
- **Task Plan View:** Before or during execution, the user sees numbered steps with current status (`pending`, `awaiting_approval`, `awaiting_human_handoff`, `running`, `completed`, `failed`, `denied`, `expired`, `skipped`, `aborted`).
- **Risk-Tiered Approval Cards (Exact Single-Use Binding):**
  - *Tier 0 (Read-Only / Internal):* Search local memory, list files in granted folder, read active safe file -> auto-allowed within granted scope.
  - *Tier 1 (Low-Risk Local State):* Open allowlisted app, open URL in isolated browser -> configurable auto-allow or 1-click approve.
  - *Tier 2 (Medium-Risk Modification):* Create/edit files in granted folder, fill non-sensitive web form draft -> explicit approval required (bound to exact `approval_id` + `args_sha256`; optional explicit session workspace scope grant for repeated folder writes, never cross-tool reuse).
  - *Tier 3 (High-Risk / External / Destructive):* Move file to Recycle Bin, overwrite existing file, submit web form, send email/message via integration -> **mandatory explicit per-action confirmation** bound to a single-use `approval_id` + `args_sha256` with exact target preview; never auto-approved globally.
- **Human Handoff:** For logins, OTPs, 2FA, CAPTCHAs, or payments, JARVIS pauses the task, brings the isolated browser or prompt to attention, and waits for the user to click *"I've completed this step — Resume"*.

### 2.5 Browser & Desktop Automation (`UC-04`, `UC-05`)
- **Browser Automation (Playwright):**
  - Uses a dedicated `JARVIS Browser Profile` directory inside user app data so the user's personal browser cookies, banking sessions, and saved passwords are never exposed by default.
  - Supports domain allow/block lists, popup/download restriction (downloads quarantined or routed to granted folder with confirmation), and DOM text sanitization against prompt injection.
- **Desktop Automation (Windows UIA / Pywinauto):**
  - MVP: Safe app launch (from Start Menu / discovered installed apps or user allowlist), window focus, and scoped filesystem operations.
  - v1.0: Inspect and interact with standard Windows UI Automation trees (buttons, text fields, menus) with strict per-app permissions.
  - **Restricted PyAutoGUI Fallback (v1.0, disabled by default):** Only available if UIA cannot expose a control, requires explicit user opt-in warning per workflow, verifies target window foreground title/bounds before every input event, and aborts immediately on mouse/keyboard user takeover.

### 2.6 Onboarding, Settings, Accessibility & Diagnostics (`UC-10`)
- **First-Run Onboarding:** Step-by-step setup explaining: (1) what stays local vs. what goes to cloud AI APIs, (2) language preferences, (3) microphone test, (4) granted local folder scope, (5) API key / sign-in setup.
- **Settings Center:** Provider selection & API key management, voice/mic devices, global hotkeys, memory mode, permission grants manager, performance/low-RAM mode (disables 3D orb), and audit log viewer/export.
- **Diagnostics Bundle:** One-click *"Export Redacted Diagnostic Bundle"* (logs with API keys, file contents, and PII stripped) for customer support.

---

## 3. Acceptance Criteria (Product-Level)

1. A new non-technical Windows 10/11 user can install JARVIS, complete onboarding in under 5 minutes without opening a terminal, and hold a Hinglish conversation via text and Push-to-Talk voice.
2. On an 8 GB RAM machine with a standard browser open, JARVIS remains responsive without triggering OS out-of-memory crashes, and offers a Low-Memory/2D visual toggle.
3. No tool execution can run unrestricted shell commands, read files outside granted folders, or perform Tier 3 destructive/external actions without explicit user approval visible in the UI.
4. Every memory stored by JARVIS can be inspected, edited, and deleted by the user, with deletion reflected immediately in subsequent prompts and FTS5 search.
5. Disconnecting from the internet cleanly switches JARVIS to Offline Mode without crashing, preserving chat history and local memory search.

---

## 4. Open Product Ambiguities Identified in Phase 1
*(Tracked in [14-RISK-REGISTER-AND-OPEN-QUESTIONS.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/14-RISK-REGISTER-AND-OPEN-QUESTIONS.md) for stakeholder decision before Phase 2)*

1. **Monetization / AI Credential Model:** Will v1.0 ship primarily as **BYOK (Bring Your Own Gemini API Key)**, a **managed SaaS subscription (via JARVIS backend proxy)**, or a **hybrid**? *(Architecture supports both via provider abstraction, but onboarding and billing depend on this choice.)*
2. **Playwright Chromium Distribution:** Bundle ~150–300 MB browser binary inside installer (larger download) vs. download on first browser-task use (smaller installer, needs internet on first use) vs. opt-in Microsoft Edge CDP mode?
3. **3D Orb Default State on 8 GB Hardware:** Should the Three.js/R3F 3D visualizer be off/2D-by-default on <= 8 GB RAM machines and enabled automatically on >= 16 GB + dedicated GPU, or enabled everywhere with FPS throttling?
