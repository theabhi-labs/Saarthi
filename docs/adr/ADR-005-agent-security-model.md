# ADR-005: Agent Security & Permission Model

| Metadata | Value |
| :--- | :--- |
| **ADR ID** | `ADR-005` |
| **Status** | Proposed (Accepted for Phase 1 Baseline — Amended in Phase 1 Audit) |
| **Date** | 2026-12-16 |
| **Impacted Requirements** | `FR-030`–`FR-048`, `FR-052`, `NFR-010`–`NFR-017` |

---

## 1. Context
Commercial desktop assistants that automate browsers, files, and Windows applications face severe security hazards: **indirect prompt injection** from untrusted websites/PDFs, accidental destructive file deletion, credential theft from personal browser profiles, and unsafe OS command execution.

## 2. Considered Options

### Option A: Permissive Developer Agent (Unrestricted Shell + Full Filesystem + User's Default Chrome)
- **Rejected immediately.** Violates commercial safety principles and invites catastrophic data loss, malware-like behavior via prompt injection, and personal session hijacking.

### Option B: Strict Read-Only Assistant (No Desktop/Browser Tools)
- **Rejected.** Fails core product vision of user-approved multi-step task execution.

### Option C: Capability-Based Least Privilege + Tiered Risk Gates + Untrusted-Input Isolation
- **Design Pillars:**
  1. **Zero Unrestricted Shell / Arbitrary Code Execution:** No `cmd.exe`, `powershell.exe`, `bash`, or Python `exec` tool is exposed to the AI model. Only narrow, declarative, Pydantic-validated tools (`extra='forbid'`) exist (`fs.read_text`, `browser.open_url`, `app.launch`, etc.).
  2. **Zero-Trust Renderer & Main-Only Auth Boundary (Added in Phase 1 Audit):** Electron Renderer runs sandboxed with zero access to backend bearer tokens, generic HTTP proxies, Node APIs, or secrets (`NFR-010`, `NFR-016`). Only Electron Main authenticates FastAPI calls on behalf of scoped typed Preload operations.
  3. **Four-Tier Risk Model & Exact Single-Use Approval Binding (`NFR-017`):**
     - `Tier 0 (Read/Inspect in granted scope)`: Auto-allowed after initial workspace/scope grant.
     - `Tier 1 (Low-Risk Reversible Local)`: e.g., open allowlisted app, open URL in isolated browser -> configurable per-app/domain or 1-click prompt.
     - `Tier 2 (Local/Draft Modification)`: Write/modify file inside granted workspace, fill non-sensitive web form without submitting -> explicit approval required (optional explicit session workspace scope grant for folder writes, never cross-tool reuse).
     - `Tier 3 (High-Risk / Destructive / External Side-Effect)`: Move to Recycle Bin, overwrite existing file, submit form, send email/message, enable `PyAutoGUI` fallback -> **mandatory per-action approval** with exact target preview; never auto-approved globally.
     - **Cryptographic Exact Binding:** Every pending `Tier 2`/`Tier 3` approval creates a single-use `action_approvals` record bound to `(step_id, tool_name, args_canonical_json, args_sha256)` with a 5-minute TTL. Arbitrary argument edits on approval are rejected; `COMP-SEC-POLICY` atomically transitions the approval to `consumed` inside SQLite before tool execution so approvals can never be replayed or applied to modified arguments.
  4. **Scoped Workspace Sandbox:** File tools verify canonical resolved paths (`Path.resolve(strict=False)` + symlink/junction escape check) against user-granted workspace folders (`permissions` table).
  5. **Isolated Browser Profile:** Playwright launches with a dedicated JARVIS profile (`%LOCALAPPDATA%/JARVIS/browser-profile`), never accessing the user's primary Chrome/Edge cookies or saved passwords by default.
  6. **Defense-in-Depth Prompt-Injection Mitigation (Amended in Phase 1 Audit):** Structural delimiters (`<untrusted_content source="...">`) are **only a secondary heuristic signal—not a complete prompt-injection solution**. External web/PDF/document/email content is treated as untrusted data enforced by: independent backend Policy Engine validation on every tool call, exact single-use `args_sha256` user approval binding, strict secret exclusion from LLM context, output sanitization/truncation, and mandatory `Tier 3` side-effect gates (`DOC-08` `SEC-01`).
  7. **Non-Elevated Execution & Append-Only Audit Trails:** JARVIS runs strictly as a standard Windows user (never UAC-elevated, UIPI respected). `audit_logs` uses SQLite append-only triggers + hash chaining (protecting against app/agent tampering, with documented user-space OS limitations in `DOC-08`).

## 3. Decision
**Accept Option C (Capability-Based Least Privilege with Tiered Risk Gates & Sandboxed Execution).**

## 4. Consequences
- **Positive:** Strong defense-in-depth against prompt injection and accidental user harm; every tool execution is auditable (`audit_logs`) and interruptible via Kill Switch (`FR-033`).
- **Negative / Risk:** Users experience more approval prompts on multi-step write/submit tasks. Mitigated in UI by grouping safe sequential `Tier 0` read steps into one clear plan card and reserving interruptions for genuine `Tier 2/3` boundaries.
