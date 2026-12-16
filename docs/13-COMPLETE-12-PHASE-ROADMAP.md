# 13 — Complete 12-Phase Development Roadmap

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-13` |
| **Version** | `1.1.0-phase1-audited` |
| **Structure** | Phases 1–7 = **MVP (`v0.5`, all `P0` FR/NFR)**, Phases 8–10 = **Commercial `v1.0` (all `P1` FR/NFR)**, Phases 11–12 = **Post-v1.0 Ecosystem (`v1.1+`, `P2`)** |

---

## Roadmap Overview

```mermaid
flowchart LR
    P1["Phase 1<br/>Blueprint & ADRs"] --> P2["Phase 2<br/>Repo, CI & Contracts"]
    P2 --> P3["Phase 3<br/>Electron Shell & Sidecar"]
    P3 --> P4["Phase 4<br/>AI Abstraction & Voice"]
    P4 --> P5["Phase 5<br/>Memory & Hinglish FTS5"]
    P5 --> P6["Phase 6<br/>Agent, Policy & MVP Tools"]
    P6 --> P7["Phase 7<br/>Onboarding, A11y & MVP Gate"]
    P7 --> P8["Phase 8<br/>UIA, Docs & Vector Eval"]
    P8 --> P9["Phase 9<br/>Integrations & Hands-Free"]
    P9 --> P10["Phase 10<br/>Signing, Installer & v1.0 Launch"]
    P10 --> P11["Phase 11<br/>Multi-Provider & Routines"]
    P11 --> P12["Phase 12<br/>Plugin SDK & Growth"]
```

---

## Detailed Phase Breakdown

### Phase 1: Foundation & Product Planning *(Current Phase)*
- **Deliverables:** All 21 blueprint documents in `/docs`, ADRs `001–005`, requirements traceability, threat model, Phase 1 acceptance checklist.
- **Exit Gate:** Stakeholder sign-off on Phase 1 docs and resolution of key open questions (`DOC-14`).

### Phase 2: Repository Scaffolding, CI & Contract Foundations
- **Dependencies:** Phase 1 sign-off.
- **Scope:** Monorepo structure (`apps/desktop`, `apps/backend`), Python/TS tooling (`ruff`, `mypy`, `eslint`, `tsc`), GitHub Actions PR CI, SQLite migration runner + initial DDL (`DOC-06`), Pydantic <-> TypeScript contract sync, `MockProvider`, `pip-licenses` check.
- **Exit Gate:** Green CI running `pytest` + `vitest` + license check on every commit.

### Phase 3: Desktop Shell, Sidecar Supervision & 8 GB RAM Gate
- **Dependencies:** Phase 2.
- **Scope:** Sandboxed Electron Main/Preload/Renderer (`ADR-001`), system tray, global hotkey, Python FastAPI sidecar spawning with ephemeral port + 256-bit bearer token held exclusively in Main (`NFR-011`, `NFR-016`), typed Preload IPC domain bridge, Main-to-Backend WS event loop, clean shutdown/Job Object cleanup, Windows DPAPI vault wrapper, **8 GB RAM baseline measurement (`ADR-001` gate)**.
- **Exit Gate:** Sidecar auto-restart, zero orphan processes on close, idle RAM `<= 500 MB` verified on 8 GB Windows hardware.

### Phase 4: AI Provider Abstraction, Streaming Chat & PTT Voice
- **Dependencies:** Phase 3.
- **Scope:** `LLMProvider` & `VoiceProvider` interfaces (`ADR-003`), Gemini API streaming text adapter, Gemini Live API Push-to-Talk audio spike & adapter, Web Audio PCM capture with input/output device selection (`FR-016`, `P0`) + Main-bridged WS streaming + live transcript UI, barge-in/`Esc` cancellation, Hinglish conversation prompt tuning.
- **Exit Gate:** Reliable English/Hindi/Hinglish text & PTT voice conversation with working barge-in and mockable CI tests.

### Phase 5: Long-Term Memory (SQLite + FTS5) & Memory Inspector
- **Dependencies:** Phase 2, Phase 4.
- **Scope:** `memory_items` + `memory_fts` triggers, Hinglish token normalizer, capture modes (`Ask Before Saving` / `Auto-Save Preferences` / `Manual Only`), Memory Inspector UI (search, edit, pin, export, delete), retention pruning.
- **Exit Gate:** `< 50 ms` FTS5 query across 10k rows; 200-query Hinglish recall baseline measured; immediate UI edit/delete reflection.

### Phase 6: Agent Lifecycle, Security Policy & MVP Safe Tools
- **Dependencies:** Phase 4, Phase 5.
- **Scope:** `COMP-BE-AGENT` state machine (`DOC-09`), `COMP-SEC-POLICY` (`Tier 0–3`, single-use `action_approvals` + `args_sha256` binding), Approval Cards UI & Kill Switch, Scoped File tools (canonical path sandbox + Recycle Bin delete), Safe App Launcher, PDF/TXT/MD/CSV reader (`pypdf`/`pdfplumber`), Isolated Playwright Browser automation + Human Handoff, append-only `audit_logs` (with SQLite triggers + hash chain) & UI viewer.
- **Exit Gate:** 100% pass on Path Traversal, Prompt Injection, Approval Bypass, and Human Handoff security test suites (`DOC-11`).

### Phase 7: Guided Onboarding, Accessibility, Offline Mode & **MVP (`v0.5`) Release**
- **Dependencies:** Phase 6.
- **Scope:** First-run onboarding wizard (privacy disclosure, language, mic test, folder grant, API key setup), Offline Mode graceful degradation, WCAG 2.1 AA audit (`axe-core`, keyboard-only nav, `prefers-reduced-motion` 2D orb fallback, DPI scaling `100–200%`), packaged Electron + PyInstaller `--onedir` E2E tests.
- **Exit Gate:** All MVP `P0` `FR`/`NFR` criteria satisfied; internal Alpha dogfooding on 8 GB Windows 10/11 laptops.

### Phase 8: Windows UI Automation (`pywinauto`), Rich Docs & Hybrid Memory Eval
- **Dependencies:** Phase 7 (MVP).
- **Scope:** Non-elevated Windows UIA (`pywinauto`) inspect & control tools with dedicated STA worker thread (`FR-047`), restricted opt-in `PyAutoGUI` fallback with foreground verification (`FR-048`), `.docx`/`.xlsx` document workflows (`FR-054`), automated memory conflict detection & supersession (`FR-024`, `P1`), **Phase 8 Vector Memory Evaluation Spike** (`ADR-004` benchmark check informing `FR-025` `v1.1+` decision).
- **Exit Gate:** UIA works reliably across DPI scales without stalling voice/UI; vector search decision finalized based on data.

### Phase 9: Third-Party Integrations, Optional Hands-Free Voice & Diagnostics
- **Dependencies:** Phase 8.
- **Scope:** OAuth 2.0 PKCE connector framework + DPAPI token refresh (`FR-049`), initial connectors (e.g., Google Calendar, Gmail draft/read, Notion), purely in-memory Incognito chat sessions (`FR-005`, `P1`), optional opt-in Wake-Word / VAD voice mode (`FR-015`, must pass 8 GB RAM & false-trigger gates), redacted Diagnostics Bundle export (`FR-053`), Hindi UI string localization (`NFR-032`).
- **Exit Gate:** Scoped connectors pass `Tier 3` outbound approval gates; diagnostics bundle verified secret-free.

### Phase 10: Code Signing, Commercial Installer, Auto-Updater & **Public `v1.0` Release**
- **Dependencies:** Phase 9.
- **Scope:** Authenticode code signing pipeline (`DOC-12`), NSIS installer + Playwright setup flow, signed `electron-updater` with pre-migration DB backups, AV/SmartScreen reputation clearance, opt-in crash telemetry, closed/open Beta soak test.
- **Exit Gate:** `>= 99.5%` crash-free beta sessions, clean-VM Windows 10 & 11 install/upgrade/uninstall pass, all `P0` + `P1` criteria met -> **Public `v1.0` Launch**.

### Phase 11: Multi-Provider Routing, Hybrid Vector Memory & Routines (`v1.1`)
- **Dependencies:** Phase 10.
- **Scope:** Additional `LLMProvider` adapters (OpenAI, Anthropic, optional local Ollama for `>= 16 GB` RAM machines), hybrid semantic vector retrieval (`FR-025`, `P2`—if triggered by Phase 8 evaluation within 8 GB RAM budget), user-authored repeatable workflows/macros with step-level safety ceilings.

### Phase 12: Extensible Plugin SDK & Cloud Sync (`v1.2+`)
- **Dependencies:** Phase 11.
- **Scope:** Sandboxed community integration SDK, optional end-to-end encrypted memory/settings backup & multi-device sync, optional MSIX / Microsoft Store distribution channel.
