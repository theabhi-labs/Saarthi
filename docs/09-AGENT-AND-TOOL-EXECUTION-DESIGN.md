# 09 — Agent & Tool Execution Design: JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-09` |
| **Version** | `1.1.0-phase1-audited` |
| **Related ADRs** | `ADR-002`, `ADR-003`, `ADR-005` |
| **Linked Requirements** | `FR-030`–`FR-049`, `FR-054`, `NFR-017`, `NFR-020`–`NFR-023` |

---

## 1. Agent Lifecycle State Machine

Every multi-step user request requiring tools runs inside `COMP-BE-AGENT` using an explicit, persisted, interruptible state machine (`tasks` + `task_steps` in SQLite). All 10 state values below match the `tasks.state` CHECK constraint in `DOC-06` and WebSocket events in `DOC-07` 1:1.

```mermaid
stateDiagram-v2
    [*] --> planning: User Goal Received
    planning --> executing: Plan Valid (Tier 0/1 Only)
    planning --> awaiting_approval: Next Step is Tier 2/3
    planning --> completed: Direct Answer (No Tools Needed)
    planning --> failed: Planning Error / Unclear Goal

    awaiting_approval --> executing: Exact approval_id + args_sha256 Verified & Consumed
    awaiting_approval --> aborted: User Denies / Kill Switch / Timeout

    executing --> awaiting_human_handoff: Login / 2FA / CAPTCHA / Payment Detected
    awaiting_human_handoff --> executing: User Clicks Resume
    awaiting_human_handoff --> aborted: User Cancels

    executing --> observing: Tool Finished
    observing --> verifying: Check Post-Condition & Step Budget
    verifying --> planning: More Steps Needed (Next Step)
    verifying --> awaiting_approval: Next Step Needs Approval
    verifying --> completed: Goal Verified Satisfied
    verifying --> recovering: Recoverable Tool Failure
    recovering --> executing: Retry (<= Max Retries)
    recovering --> failed: Retries Exhausted

    executing --> aborted: Global Kill Switch (Esc/Stop)
    completed --> [*]
    failed --> [*]
    aborted --> [*]
```

### Lifecycle Phase Responsibilities
1. **Plan (`planning`):** Model proposes structured step list + next tool call with Pydantic-typed arguments. System enforces `step_budget <= 15`.
2. **Permission Check (`COMP-SEC-POLICY`):** Independently validates Pydantic argument schema (`extra='forbid'`), resolves canonical paths/domains, classifies Risk Tier (`Tier 0–3`), checks `permissions` grants. For `Tier 2` (when ungranted) or `Tier 3`, creates a single-use `action_approvals` row (`args_sha256`, `expires_at = +5m`).
3. **Gate (`awaiting_approval` / `awaiting_human_handoff`):** Suspends execution safely without holding locks; pushes `task.approval_required` card to UI via Main showing exact `approval_id`, target, canonical arguments, and `args_sha256`. On approval, `COMP-SEC-POLICY` atomically verifies and consumes the `action_approvals` record before dispatch; modified arguments require a new approval challenge.
4. **Execute (`executing` -> `COMP-AUTO-EXEC`):** Runs bounded tool (`timeout <= 60s`) with an attached `asyncio.Event` cancellation token.
5. **Observe (`observing`):** Captures bounded structured output, strips script/hidden injection noise, truncates oversized dumps, wraps external text in `<untrusted_content>` delimiters as a secondary signal (`SEC-01`—recognizing delimiters alone are not a complete prompt-injection defense), and writes an append-only `audit_logs` entry.
6. **Verify (`verifying`):** Checks deterministic post-conditions (e.g., did file actually get written? did browser navigate to expected domain?) rather than blindly assuming success.
7. **Recover or Report (`recovering` / `completed` / `failed` / `aborted`):** On transient non-side-effecting failure (e.g., Playwright element timeout), attempts bounded recovery (up to 2 retries); on unrecoverable error or abort, reports exact completed vs. pending steps cleanly to the user.

---

## 2. Declarative Tool Registry & Risk Classification

> [!IMPORTANT]
> The AI model may **only** invoke tools registered in the declarative catalog below. There is **no** shell, PowerShell, CMD, or Python `eval` tool.

| Tool Name | Release | Purpose | Default Risk Tier | Policy Guardrails |
| :--- | :--- | :--- | :--- | :--- |
| `memory.search` | MVP | Query local SQLite FTS5 memory | `Tier 0` | Read-only local |
| `fs.list_dir` | MVP | List files/folders in granted root | `Tier 0` | Path must resolve inside granted workspace |
| `fs.read_text` | MVP | Read `.txt`/`.md`/`.csv` excerpt | `Tier 0` | Granted workspace only; max `25 MB` |
| `doc.extract_pdf` | MVP | Extract bounded pages/text from PDF | `Tier 0` | Granted workspace only; max 50 pages/pass (`pypdf`/`pdfplumber`) |
| `app.list_installed` | MVP | List Start Menu / allowlisted apps | `Tier 0` | Read-only registry/Start Menu index |
| `app.launch` | MVP | Launch an allowlisted desktop app | `Tier 1` | Allowlist/discovered apps only; no arbitrary CLI args injection |
| `browser.open_url` | MVP | Navigate isolated Playwright tab | `Tier 1` | `http/https` only (blocks `file://`, `javascript:`); domain blocklist check |
| `browser.extract_page` | MVP | Read visible text/tables from tab | `Tier 0` | Bounded/sanitized output; tagged `<untrusted_content>` + enforced via `SEC-01` |
| `browser.fill_draft` | MVP | Type into non-sensitive form inputs | `Tier 2` | Blocked on password/OTP/card inputs (`FR-042` handoff instead) |
| `fs.write_file` | MVP | Create/save new file in workspace | `Tier 2` | Granted workspace only; if overwriting existing file -> **`Tier 3`** |
| `fs.move_to_recycle_bin` | MVP | Soft-delete file via Recycle Bin | `Tier 3` | Mandatory per-action approval; never permanent `unlink` |
| `browser.click_submit` | MVP | Click submit/confirm buttons on web | `Tier 3` | Mandatory per-action approval with button label & URL preview |
| `doc.create_docx_xlsx` | v1.0 | Generate formatted Office docs | `Tier 2` | Granted workspace only |
| `uia.inspect_window` | v1.0 | Read UIA accessibility tree of app | `Tier 0` | Non-elevated windows only; skips `IsPassword` elements |
| `uia.invoke_control` | v1.0 | Click button / set text via UIA | `Tier 2` / `Tier 3` | Per-app permission; irreversible actions (Send/Delete) = `Tier 3` |
| `input.pyautogui_fallback` | v1.0 | Coordinate click/type fallback | `Tier 3` | Disabled by default; requires explicit opt-in + foreground PID check |
| `integration.read` | v1.0 | Read Calendar/Email/Notion items | `Tier 0` / `Tier 1` | OAuth scope check + DPAPI token |
| `integration.write` | v1.0 | Send email / create calendar event | `Tier 3` | Mandatory per-action preview & approval |

---

## 3. Timeouts, Retries & Failure Handling

| Parameter | Value (`[ASSUMPTION - NEEDS VALIDATION]`) | Behavior on Breach |
| :--- | :--- | :--- |
| **Max Steps per Task** | `15` steps | Pause task; ask user *"Step limit reached — continue?"* |
| **Per-Tool Timeout** | `30s` (FS/UIA/Doc), `60s` (Playwright nav) | Cancel tool worker, log timeout, trigger Recovery or Fail |
| **Approval Wait Timeout** | `5 minutes` | Mark `action_approvals.status = 'expired'` and `task_steps.status = 'expired'`; transition task to `aborted` (never auto-approve on timeout!) |
| **Total Task Wall Timeout** | `10 minutes` (excluding human wait) | Abort active run, preserve partial results |
| **Tool Retries** | Max `2` retries on transient I/O/element lag | Do NOT retry `Tier 3` side-effecting calls automatically (avoid double-send!) |
| **Kill Switch Latency** | `< 250 ms` local propagation target | `Esc` or Stop button cancels `asyncio.Task` + closes active Playwright action |

---

## 4. Human Handoff Protocol (`FR-042`)

Whenever Playwright or UIA encounters:
- `<input type="password">`, OTP/2FA fields, security keys, or Windows Hello prompts
- CAPTCHA / "Verify you are human" widgets (never bypassed, per policy)
- Payment, checkout, or irreversible account-settings pages

The Agent Engine **immediately**:
1. Transitions task state to `awaiting_human_handoff`.
2. Brings the isolated browser or app window forward (or highlights it) and explains clearly in the user's language (English/Hinglish/Hindi): *"Login / CAPTCHA required — please complete it directly, then click Resume."*
3. Suspends all model tool execution until the user clicks **Resume** or **Cancel**.
