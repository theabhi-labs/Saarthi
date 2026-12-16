# 14 — Risk Register, Cost Considerations & Open Questions

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-14` |
| **Version** | `1.1.0-phase1-audited` |
| **Review Cadence** | Re-evaluated at every phase exit gate |

---

## 1. Technical & Product Risk Register (`RSK-01` to `RSK-10`)

| Risk ID | Risk Description | Likelihood | Impact | Mitigation Strategy | Owner / Gate |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`RSK-01`** | **8 GB RAM Exhaustion:** Electron + Python + active Playwright + user's Chrome causes swapping or OS slowdowns. | High | High | Single Electron window, 2D orb default on `<= 8 GB` RAM, close idle Playwright after 5m, Phase 3 RAM benchmark gate with Tauri v2 fallback (`ADR-001`). | Tech Lead / Phase 3 |
| **`RSK-02`** | **Windows Defender / SmartScreen False Positives on PyInstaller:** Public users get AV blocks on `jarvis-core.exe`. | High | Critical | Use PyInstaller `--onedir` (not `--onefile`), mandatory Authenticode signing, pre-release Microsoft Security sample submission (`DOC-12`). | Release Eng / Phase 10 |
| **`RSK-03`** | **Indirect Prompt Injection via Web/PDFs/Emails:** Malicious content tricks agent into proposing unauthorized file/browser actions. | Medium | Critical | Multi-layer defense (`SEC-01`): independent Policy Engine validation, strict Pydantic schemas (`extra='forbid'`), secret exclusion from LLM context, output bounding/sanitization, exact single-use `args_sha256` `Tier 2/3` approval (`ADR-005`), and secondary delimiters. | Security Arch / Phase 6 |
| **`RSK-04`** | **Gemini Live API Hinglish / Latency Gaps:** Code-switched Hinglish speech misrecognized or regional RTT exceeds 2.8s. | Medium | High | Early Phase 4 technical spike; visible live transcript with 1-click edit (`FR-011`); provider abstraction allows swapping STT/TTS pipeline if needed (`ADR-003`). | AI Lead / Phase 4 |
| **`RSK-05`** | **Commercial Licensing Violation (e.g., AGPL PDF/libs):** Accidental inclusion of AGPL library like `PyMuPDF` in proprietary build. | Medium | High | Explicit ban on AGPL in `DOC-05`; use `pypdf`/`pdfplumber`; automated `pip-licenses` CI gate from Phase 2 (`DOC-11`). | Tech Lead / Phase 2 |
| **`RSK-06`** | **Orphaned Python / Chromium Processes:** App crash or abrupt close leaves background processes holding locks or RAM. | Medium | Medium | Windows Job Object assignment from Electron Main (`NFR-023`) + startup stale-process check. | Desktop Lead / Phase 3 |
| **`RSK-07`** | **COM / UIA Freezing FastAPI Event Loop:** `pywinauto` blocks `asyncio`, stalling voice audio or SSE streams. | Medium | High | Dedicated single-threaded STA worker executor for all UIA/COM calls (`ADR-002`). | Backend Lead / Phase 8 |
| **`RSK-08`** | **Playwright Binary Bloat & Updates:** Bundling Chromium inflates installer; external downloads can fail behind corporate proxies. | Medium | Medium | Evaluate first-run vs bundled option (`OQ-02`); show clear progress + proxy-aware retry. | Release Eng / Phase 6 |
| **`RSK-09`** | **FTS5 Hinglish Recall Shortfall:** Pure lexical FTS5 misses semantic paraphrases across Hindi/English. | Medium | Medium | Write-time bilingual keyword tagging + Hinglish normalizer (`ADR-004`); Phase 8 quantitative trigger for hybrid vector search. | AI/Data Lead / Phase 5 & 8 |
| **`RSK-10`** | **API Cost Overruns / Rate Limits (if Managed SaaS):** Unbounded agent loops or continuous voice burn user/company quota. | Medium | High | Hard step budgets (`<= 15`), context token caps, PTT default (no always-on cloud streaming), BYOK support (`OQ-01`). | PM / Phase 4 & 10 |
| **`RSK-11`** | **Same-User Malware Threat Against DPAPI & Local DB:** Malware running under the same Windows user account can decrypt `CurrentUser` DPAPI secrets or modify user-space `jarvis.db`. | Low–Medium | High | Explicit threat-model disclosure (`DOC-06`, `DOC-08`); minimize local attack surface via zero-trust sandboxed Renderer (`SEC-05`), no arbitrary shell (`NFR-013`), and un-elevated execution. | Security Arch / Phase 3 & 7 |

---

## 2. Cost Considerations (Marked for Verification)

> [!NOTE]
> No live API pricing, certificate fees, or cloud hosting quotes were queried in Phase 1. All financial figures below are **structural cost drivers requiring live vendor verification** before commercial budgeting.

1. **AI API Usage Costs (`Gemini API` / `Gemini Live API`):**
   - Live bidirectional audio streaming typically consumes significantly more per-minute token/audio units than text chat (`[VERIFY CURRENT GOOGLE AI PRICING]`).
   - Agent multi-step tool loops multiply input token volume because conversation history + tool schemas + page/PDF observations are resent each step -> mitigated by truncating tool outputs and capping `step_budget`.
2. **Code Signing Certificate / Azure Trusted Signing:**
   - Annual subscription or certificate fee required for Windows Authenticode signing (`[VERIFY CURRENT PRICING & ELIGIBILITY]`).
3. **CI/CD Runner Minutes:**
   - GitHub Actions `windows-latest` runners consume higher per-minute multipliers than Linux runners (`[VERIFY PLAN QUOTA]`); mitigate by running Python/TS lint & pure unit tests on Ubuntu and Windows-specific/E2E/packaging builds on `windows-latest`.
4. **Backend Relay / Auth Infrastructure (Only if Managed SaaS Chosen):**
   - If JARVIS offers a commercial subscription instead of pure BYOK, a lightweight cloud auth + billing + API key proxy service will be required (adds hosting, rate-limiting, and compliance scope).

---

## 3. Assumptions Requiring Early Verification (Phase 2–4 Spikes)

1. `[ASSUMPTION]` Combined Electron + Python FastAPI idle RAM can remain `<= 400–500 MB` on Windows 10/11 8 GB RAM (`ADR-001` Phase 3 gate).
2. `[ASSUMPTION]` Standard Python 3.11/3.12 Windows distribution ships SQLite compiled with `FTS5` enabled (`DOC-05` Phase 2 check).
3. `[ASSUMPTION]` Gemini Live API supports reliable Hindi-English code-switched audio input/output with acceptable latency from India (`DOC-10` Phase 4 spike).
4. `[ASSUMPTION]` `pypdf` / `pdfplumber` handles Indian multilingual PDFs (Unicode Devanagari + English tables) accurately enough without needing AGPL `PyMuPDF` (`DOC-05` Phase 2/6 check).

---

## 4. Open Questions Requiring Stakeholder / Owner Approval (`PENDING`)

> [!IMPORTANT]
> **Status: PENDING OWNER APPROVAL.** Do not make irreversible product or business commitments on these items during Phase 1. The architecture supports all options below cleanly via its modular boundaries, and **owner sign-off** is required before finalizing Phases 4, 6, and 10:

1. **`OQ-01` — Commercial Credential & Monetization Model (v1.0) `[PENDING OWNER APPROVAL]`:**
   - **Option A (BYOK-First):** Users supply their own Gemini API key during onboarding (zero server-side AI cost for you, ideal for prosumers/early launch, higher friction for non-technical users).
   - **Option B (Managed Subscription):** Users sign into a JARVIS account and pay a monthly plan while a cloud proxy handles API keys (best mainstream UX, requires cloud billing/proxy backend).
   - **Option C (Hybrid):** Managed free/pro tier + optional BYOK in Settings.
2. **`OQ-02` — Playwright Chromium Delivery `[PENDING OWNER APPROVAL]`:**
   - **Option A:** Download Chromium (~150–300 MB) on-demand the first time the user enables Browser Automation (smaller initial installer).
   - **Option B:** Bundle Chromium directly inside the NSIS installer (works immediately offline/first-run, larger ~350+ MB installer).
3. **`OQ-03` — 3D Orb Visualizer Default Policy (`NFR-006` / `ADR-001`) `[PENDING OWNER APPROVAL]`:**
   - **Option A (Recommended):** Default to lightweight 2D Canvas/SVG visualizer on `<= 8 GB` RAM machines (and always when `prefers-reduced-motion` is set), with an opt-in toggle for 3D Three.js.
   - **Option B:** Enable 3D Three.js by default for all users and auto-downgrade only if FPS drops.
4. **`OQ-04` — Primary Consumer Target for Launch `[PENDING OWNER APPROVAL]`:**
   - Confirm whether **v1.0** targets Indian bilingual Windows consumers broadly (prioritizing Hinglish voice + everyday browser/doc tasks) or leans slightly toward prosumer/SMB operators first.
