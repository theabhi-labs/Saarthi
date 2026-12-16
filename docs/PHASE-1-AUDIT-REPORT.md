# Phase 1 Architecture Audit Report: JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `PHASE-1-AUDIT-REPORT` |
| **Audit Date** | 2026-12-16 |
| **Scope** | Documentation-only architectural audit & correction across all 21 Phase 1 blueprint documents + 1 new audit report |
| **Phase 2 Status** | **Not Started** (Explicitly gated until stakeholder review & `OQ-01`–`OQ-04` decisions) |

---

## 1. Issues Identified During Audit

1. **Zero-Trust Renderer Authentication Violation (`DOC-04`, `DOC-07`, `DOC-08`, `ADR-002`):**
   - `window.jarvisDesktop.getBackendBootstrap()` exposed `{ apiBaseUrl, wsBaseUrl, authToken }` directly to the React Renderer, allowing direct Renderer-to-FastAPI calls and exposing the backend bearer token to any Renderer XSS payload (`THR-03`, `THR-04`).
2. **Requirement Priority vs. Release Conflicts (`DOC-03`, `DOC-02`, `DOC-13`):**
   - `FR-005` (Incognito), `FR-016` (Audio device selection), and `FR-024` (Memory conflict supersession) were marked `P1` (v1.0) yet targeted `MVP`.
   - `FR-025` (Vector memory evaluation/enablement) was marked `P2` (post-v1.0) yet targeted `v1.0/v1.1`.
   - `FR-046` combined `P0` and `P1` in a single row, and `NFR-041` combined `v1.0` code signing with `MVP` schema migrations.
   - NFR tables lacked an explicit `Release` column aligned with `P0`/`P1`/`P2`.
3. **Database Schema & State Machine Inconsistencies (`DOC-06`, `DOC-07`, `DOC-09`):**
   - `is_incognito` appeared in the `CONVERSATIONS` ER diagram (`DOC-06`) and `POST /api/v1/conversations` (`DOC-07`) but was omitted from SQL DDL (which stated Incognito is purely in-memory).
   - `tasks.state` CHECK constraint in SQLite (`DOC-06`) omitted `'observing'` and `'recovering'` present in the `DOC-09` agent state machine, and `DOC-09`/`DOC-02` used inconsistent PascalCase vs. `snake_case` state names.
   - Approval handling lacked a dedicated single-use exact binding table, and `DOC-07` allowed `edited_args` on `/approve`, creating an argument-mutation/replay gap.
   - `audit_logs` was described as "immutable / append-only" without SQLite enforcement triggers, hash chaining, or explicit documentation of user-space OS limitations.
4. **Prompt-Injection & DPAPI Threat-Model Gaps (`DOC-08`, `DOC-09`, `ADR-005`):**
   - `<untrusted_content>` delimiters risked sounding like a primary defense rather than a secondary signal.
   - Windows DPAPI (`CurrentUser`) limitations against malicious processes running under the same Windows user account were not explicitly documented.
5. **Minor Cross-Document Terminology Drift (`DOC-05`, `DOC-08`, `DOC-13`, `ADR-004`, `ADR-005`):**
   - Tool naming drift (`fs.read_file`/`browser.navigate` vs. `fs.read_text`/`browser.open_url`), `Phase 8/9` vs. `Phase 8`, and unreferenced `FR` in `DOC-13` Phase 9 (`NFR-032`).

---

## 2. Files Modified & Created

| File | Change Summary |
| :--- | :--- |
| `docs/02-PRODUCT-REQUIREMENTS.md` | Aligned `FR-005`, `FR-016`, `FR-024`, `FR-025`, `FR-054`, canonical task step states, exact single-use `args_sha256` approval wording, and append-only audit log description. |
| `docs/03-FUNCTIONAL-AND-NONFUNCTIONAL-REQUIREMENTS.md` | Resolved `FR-005`, `FR-016`, `FR-024`, `FR-025`; split `FR-046` / `FR-054` and `NFR-041` / `NFR-042`; added `NFR-016` (Preload IPC boundary) and `NFR-017` (Single-use approval binding); added `Release` column to NFRs; updated `FR-030`, `FR-032`, `FR-041`, `FR-052`, `NFR-011`, `NFR-012`. |
| `docs/04-SYSTEM-ARCHITECTURE.md` | Removed direct Renderer-to-FastAPI arrow; enforced `Renderer -> Preload -> Electron Main -> FastAPI` boundary; made `COMP-FE-MAIN` exclusive token holder; updated sequence diagram, voice flow, and WS reconnect handling. |
| `docs/05-TECHNOLOGY-STACK.md` | Aligned Phase 8 vector evaluation reference (`FR-025` `P2 / v1.1+`). |
| `docs/06-DATABASE-DESIGN.md` | Removed `is_incognito` from ER diagram; added `'observing'` and `'recovering'` to `tasks.state` CHECK; expanded `task_steps.status` CHECK; added `action_approvals` table (`args_canonical_json`, `args_sha256`, single-use `status`, `expires_at`); updated `tool_executions` with `approval_id` & `execution_status`; added `audit_logs` `BEFORE UPDATE`/`BEFORE DELETE` triggers, `prev_hash`/`entry_hash`, and explicit user-space limitations. |
| `docs/07-API-AND-COMMUNICATION-CONTRACTS.md` | Removed `getBackendBootstrap()` and `desktop:getBootstrap`; defined zero-token narrow typed `window.jarvisDesktop` IPC namespace; documented Main-managed SSE streaming, cancellation (`/turns/{turn_id}/cancel`), WS reconnects, and error normalization; separated `/api/v1/incognito-sessions` (v1.0); replaced `edited_args` on `/approve` with `approval_id` + `args_sha256` verification. |
| `docs/08-SECURITY-AND-PRIVACY.md` | Updated `THR-01`–`THR-07`, `SEC-01`–`SEC-07`; added explicit 7-layer prompt-injection defense-in-depth noting delimiter limits; clarified Windows DPAPI `CurrentUser` same-user malware limitation and SQLite `audit_logs` limitations. |
| `docs/09-AGENT-AND-TOOL-EXECUTION-DESIGN.md` | Standardized all 10 `snake_case` state machine IDs matching `DOC-06` and `DOC-07`; aligned single-use `action_approvals` flow, `SEC-01` secondary delimiter caveat, and approval timeout status updates. |
| `docs/10-VOICE-AND-MEMORY-DESIGN.md` | Routed voice PCM streaming through `Renderer -> Preload -> Main -> authenticated WS`; aligned `FR-016` (MVP P0), `FR-005` (`v1.0`), `FR-024` (`v1.0`), and `FR-025` (Phase 8 eval -> `v1.1+`). |
| `docs/11-TESTING-AND-QUALITY-STRATEGY.md` | Added Zero-Token Renderer & Preload Boundary test suite (`NFR-016`), Exact Approval Binding & Replay Bypass suite (`NFR-017`), and `audit_logs` trigger tests; aligned MVP vs. `v1.0` exit criteria. |
| `docs/13-COMPLETE-12-PHASE-ROADMAP.md` | Moved Incognito (`FR-005`) to Phase 9 (`v1.0`), conflict supersession (`FR-024`) to Phase 8 (`v1.0`), audio endpoint selection (`FR-016`) to Phase 4 (`MVP`), vector rollout (`FR-025`) to Phase 11 (`v1.1+`), and aligned Main-only token architecture in Phase 3. |
| `docs/14-RISK-REGISTER-AND-OPEN-QUESTIONS.md` | Updated `RSK-03` to 7-layer prompt-injection defense; added `RSK-11` (same-user malware vs. DPAPI/SQLite); explicitly marked `OQ-01`–`OQ-04` as `[PENDING OWNER APPROVAL]`. |
| `docs/adr/README.md` | Updated `ADR-002` and `ADR-005` summaries and status (`Amended`). |
| `docs/adr/ADR-002-backend-architecture.md` | Documented rejection of `getBackendBootstrap()` token exposure and adoption of Main-only token + `Renderer -> Preload -> Main -> FastAPI` boundary. |
| `docs/adr/ADR-004-memory-strategy.md` | Aligned Phase 8 evaluation trigger and `P2 / v1.1+` production scope (`FR-025`). |
| `docs/adr/ADR-005-agent-security-model.md` | Added zero-trust Renderer boundary, exact single-use `args_sha256` approval binding, 7-layer prompt-injection defense, and corrected tool names (`fs.read_text`, `browser.open_url`). |
| `docs/PHASE-1-ACCEPTANCE-CHECKLIST.md` | Updated to content-verified audit checks rather than file-existence checks. |
| `docs/PHASE-1-AUDIT-REPORT.md` *(New)* | This Phase 1 audit record. |

---

## 3. Decisions Changed

1. **Renderer-to-Backend Auth (`ADR-002`, `DOC-04`, `DOC-07`):** Replaced direct Renderer-to-FastAPI calls + `getBackendBootstrap()` token handoff with **Main-exclusive token ownership** and narrow typed `Renderer -> Preload -> Main -> FastAPI` IPC mediation.
2. **Incognito Persistence Model (`DOC-06`, `DOC-07`):** Resolved ambiguity by fixing Incognito (`FR-005`, `v1.0`) as purely in-memory (`incognito_sessions`), removing `is_incognito` from `CONVERSATIONS` ER/DDL and separating `/api/v1/incognito-sessions` from persisted `/api/v1/conversations`.
3. **Approval Mutation Removal (`DOC-06`, `DOC-07`, `ADR-005`):** Removed `edited_args` from `POST /tasks/{id}/approve`; introduced `action_approvals` with single-use `args_sha256` verification so approvals cannot be replayed or mutated.

---

## 4. Security Improvements Summary

- **Credential Isolation (`NFR-016`):** Backend bearer token never enters Renderer memory or `window.jarvisDesktop`; no generic HTTP proxy exists on Preload.
- **Exact Approval Binding (`NFR-017`):** `action_approvals` atomically binds `(step_id, tool_name, canonical_args, args_sha256, expires_at)` 1:1 to `tool_executions`.
- **Prompt-Injection Defense-in-Depth (`SEC-01`):** Documented 7 layered controls explicitly acknowledging delimiters alone are insufficient.
- **Threat-Model Honesty (`DOC-06`, `DOC-08`, `RSK-11`):** Clarified Windows DPAPI (`CurrentUser`) and SQLite `audit_logs` trigger/hash-chain boundaries against same-user malware.

---

## 5. Database Corrections Summary

- Removed `is_incognito` from `CONVERSATIONS` ER diagram to match SQL DDL.
- Aligned `tasks.state` CHECK constraint to all 10 canonical states (`planning`, `awaiting_approval`, `executing`, `awaiting_human_handoff`, `observing`, `verifying`, `recovering`, `completed`, `failed`, `aborted`).
- Aligned `task_steps.status` CHECK constraint (`pending`, `awaiting_approval`, `awaiting_human_handoff`, `running`, `completed`, `failed`, `denied`, `expired`, `skipped`, `aborted`).
- Added `action_approvals` table and linked `tool_executions.approval_id` (`UNIQUE` FK) + separated `execution_status`.
- Added `prev_hash`, `entry_hash`, `trg_audit_no_update`, and `trg_audit_no_delete` on `audit_logs`.

---

## 6. Requirement Priority Corrections Summary (`P0 = MVP`, `P1 = v1.0`, `P2 = v1.1+`)

| ID | Before | After | Rationale |
| :--- | :--- | :--- | :--- |
| **`FR-005`** (Incognito Chat) | `P1` / `MVP` | **`P1` / `v1.0`** | MVP already provides local chat deletion (`FR-004`) and `Manual Only` memory mode (`FR-022`); ephemeral tool/memory session isolation belongs in `v1.0` (`Phase 9`). |
| **`FR-016`** (Audio Endpoint Selection) | `P1` / `MVP` | **`P0` / `MVP`** | Push-to-Talk voice (`FR-010`, `P0`) fails for everyday Windows users with headsets/multiple mics without input/output endpoint selection in MVP (`Phase 4`). |
| **`FR-024`** (Memory Conflict Supersession) | `P1` / `MVP` | **`P1` / `v1.0`** | MVP users edit/delete conflicts manually in Memory Inspector (`FR-023`, `P0`); automated semantic conflict supersession requires `v1.0` tuning (`Phase 8`). |
| **`FR-025`** (Hybrid Vector Retrieval) | `P2` / `v1.0/v1.1` | **`P2` / `v1.1+`** | `ADR-004` treats vector search as an optional enhancement; evaluation runs in Phase 8 (`v1.0` cycle), with production rollout deferred to `v1.1+` (`Phase 11`) if needed and within 8 GB RAM. |
| **`FR-046` & `FR-054`** (Documents) | Combined `P0/P1` | **`FR-046` (`P0`/`MVP`, `.txt/.md/.csv/.pdf`)** & **`FR-054` (`P1`/`v1.0`, `.docx/.xlsx`)** | Eliminates dual-priority ambiguity in one row. |
| **`NFR-041` & `NFR-042`** (Signing & Migrations) | Combined `P1` | **`NFR-041` (`P1`/`v1.0`, Signing)** & **`NFR-042` (`P0`/`MVP`, Migrations)** | Migrations are required from Phase 2 (`MVP`), while Authenticode signing is a `v1.0` public release gate (`Phase 10`). |

---

## 7. Remaining Risks & Unresolved Questions

- **Remaining Key Technical Risks:** `RSK-01` (8 GB RAM budget—validated at Phase 3 gate), `RSK-02` (PyInstaller SmartScreen/AV false positives—mitigated via `--onedir` + signing), `RSK-04` (Gemini Live Hinglish accuracy & latency—Phase 4 spike), `RSK-07` (UIA COM STA threading), `RSK-11` (same-user OS malware limits on DPAPI/local SQLite).
- **Unresolved Decisions (`PENDING OWNER APPROVAL` in `DOC-14`):**
  - `OQ-01`: Credential/Monetization model (`BYOK` vs. `Managed Subscription` vs. `Hybrid`).
  - `OQ-02`: Playwright Chromium delivery (on-demand download vs. bundled installer).
  - `OQ-03`: 3D Three.js visualizer default on `<= 8 GB` RAM systems (`2D default` vs. `3D default`).
  - `OQ-04`: Primary `v1.0` consumer launch focus (broad Indian bilingual consumers vs. prosumer/SMB operators first).

---

## 8. Final Phase 1 Sign-Off Recommendation

- **Architectural & Documentation Readiness:** **RECOMMEND CONDITIONAL SIGN-OFF FOR PHASE 1.** All critical security, schema, and traceability defects identified in the review are resolved and cross-verified across all 22 `/docs` files.
- **Pre-Phase 2 Gate:** Phase 2 (`Repository Scaffolding, CI & Contract Foundations`) can begin immediately once the product owner reviews this audit report and confirms preferences for `OQ-01`–`OQ-04` (or confirms Phase 2 scaffolding may proceed while `OQ-01`/`OQ-02` are finalized ahead of Phase 4/6).
