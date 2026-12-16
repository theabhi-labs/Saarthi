# 05 — Technology Stack Evaluation & Decisions

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-05` |
| **Version** | `1.0.0-phase1` |
| **Purpose** | Critically evaluate every provisional technology choice against 8 GB RAM, Windows 10/11 commercial distribution, security, licensing, and maintainability. |

---

## 1. Critical Evaluation Summary Matrix

Per Phase 1 rules, provisional stack choices are **critically evaluated**, not rubber-stamped. Where risks exist (especially around 8 GB RAM, PyInstaller AV false positives, and PyAutoGUI fragility), explicit mitigations or ADR escalations are recorded.

| Layer | Provisional Choice | Evaluation Verdict | Key Risk / Trade-off | Mitigation / Decision Record |
| :--- | :--- | :--- | :--- | :--- |
| **Desktop Shell** | Electron + React + TypeScript | **Conditionally Accepted** (with Tauri v2 noted as lighter alternative) | Chromium + Node overhead (~200–350 MB RAM baseline) on 8 GB Windows laptops; ~120+ MB installer. | Strict memory budgets, single BrowserWindow, disable unused Chromium features, evaluate Tauri v2 only if Phase 3 RAM test exceeds budget (`ADR-001`). |
| **UI & Styling** | Tailwind CSS + Zustand + Framer Motion | **Accepted** | Excessive motion harms accessibility and low-end CPUs. | Enforce `prefers-reduced-motion`, CSS transitions over heavy JS physics where possible, minimal Zustand store slices. |
| **3D Visuals** | Three.js / React Three Fiber | **Restricted / Gated** | Continuous WebGL loop wastes GPU/RAM/battery on 8 GB integrated-GPU laptops. | **Must NOT be always-on in MVP.** Provide a crisp 2D Canvas/SVG orb default on `<= 8 GB` RAM or reduced-motion systems; enable R3F only when opted-in and visible (`ADR-001`). |
| **Backend** | Python + FastAPI + Pydantic v2 | **Accepted** | GIL + blocking Win32/UIA calls can freeze async event loop; PyInstaller size & Defender false positives. | Run blocking UIA/FS/PDF calls in bounded thread pools (`anyio.to_thread`); sign all binaries (`ADR-002`, `DOC-12`). |
| **AI & Voice** | Gemini API & Gemini Live API behind abstraction | **Accepted (via Abstraction)** | Vendor lock-in, cloud latency, variable API cost, unverified Hinglish voice edge-cases. | Strict `LLMProvider` / `VoiceProvider` interfaces; mockable in tests; explicit cloud-transfer UI notice (`ADR-003`). |
| **Automation** | Playwright, Windows UIA, Pywinauto, restricted PyAutoGUI | **Conditionally Accepted** | Playwright Chromium adds ~200–400 MB active RAM; `PyAutoGUI` is brittle across DPI/focus; UIA fails on Admin windows. | Isolated Playwright profile launched on-demand & closed when idle; `PyAutoGUI` disabled by default (v1.0 opt-in only); no UAC elevation (`ADR-005`). |
| **Memory** | SQLite + FTS5 (vector later) | **Accepted** | FTS5 alone misses Hinglish synonyms and cross-script phrasing. | Add deterministic Hinglish/Roman-Hindi normalization + structured fact tags in MVP; defer vector search until benchmarked (`ADR-004`). |
| **Testing** | Pytest, Vitest, Playwright Test | **Accepted** | Real Gemini/OS UIA calls make CI flaky and costly. | Mock AI & OS boundaries in PR CI; run real UIA/packaging smoke tests on Windows runners nightly/pre-release (`DOC-11`). |
| **Packaging** | Electron Builder + PyInstaller | **Accepted with Signing Gate** | Unsigned PyInstaller EXEs frequently trigger Windows SmartScreen and antivirus false positives. | Mandatory Authenticode code signing before public beta/v1.0; evaluate NSIS vs MSIX and on-demand Playwright browser download (`DOC-12`). |
| **CI/CD** | GitHub Actions | **Accepted** | Windows runner minutes cost more than Linux; signing certificates require secure CI secrets. | Run unit/lint on Linux+Windows; build/sign/E2E on `windows-latest` (`DOC-11`, `DOC-12`). |

---

## 2. Deep-Dive Technology Assessment

### 2.1 Frontend: Electron + React + TypeScript + Tailwind + Zustand + Framer Motion + Three.js
- **Why it fits:** Single TypeScript language across Main, Preload, and Renderer; rich ecosystem for accessible components (e.g., Radix/Headless UI primitives), Markdown rendering, and Playwright Test compatibility.
- **Critical Concern — 8 GB RAM Constraint:** Running Electron (~250 MB) + Python FastAPI (~150 MB) + active Playwright Chromium (~300 MB) + Windows OS (~3 GB) + user's Chrome (~1.5 GB) pushes memory close to 5.5–6.5 GB.
  - *Engineering Rule:* Keep only ONE Electron `BrowserWindow` alive (hide to tray rather than spawning multiple windows), disable background WebGL rendering when minimized or on low-RAM profile, and terminate idle Playwright browser instances after an inactivity timeout (e.g., 5 minutes).
- **Licensing Check:** Electron, React, TypeScript, Tailwind CSS, Zustand, Framer Motion, and Three.js are all permissive open-source licenses (MIT) — `[NEEDS VERIFICATION: exact package lockfile audit in Phase 2]`.

### 2.2 Backend: Python 3.11/3.12 + FastAPI + Pydantic v2
- **Why it fits:** Python dominates Windows desktop automation (`pywinauto`, `comtypes`, `pywin32`), document extraction (`pypdf`/`pymupdf`—note PyMuPDF AGPL vs MIT/Apache `pypdf`! **CRITICAL LICENSING CATCH**), and Playwright + GenAI SDKs.
- **Licensing Catch Identified Early:**
  > [!WARNING]
  > **PDF Library Licensing:** `PyMuPDF` (`fitz`) is licensed under **AGPL-3.0** (commercial license required for closed-source commercial distribution), whereas **`pypdf`** (BSD-3-Clause) or **`pdfplumber` / `pdfminer.six`** (MIT) are permissive for commercial products! Phase 2 implementation **must select a permissive PDF library** (`pypdf` / `pdfplumber`) unless a commercial license is purchased. `[VERIFICATION REQUIRED in Phase 2]`
- **Concurrency Model:** FastAPI's `asyncio` event loop must never be blocked by COM/UIA calls or heavy PDF parsing. UIA/COM automation requires Single-Threaded Apartment (STA) thread affinity on Windows—run UIA inside a dedicated single-threaded STA worker executor.

### 2.3 AI Layer: Gemini API & Gemini Live API (`google-genai` SDK)
- **Strengths:** Native multimodal + bidirectional low-latency Live Audio API well-suited for conversational Hinglish voice without stitching three separate STT -> LLM -> TTS vendors in MVP.
- **Risks & Unverified Items:**
  - Exact Gemini Live API session duration limits, reconnect semantics, regional India latency, audio codec requirements (e.g., 16kHz PCM), and per-minute cost are `[ASSUMPTION - NEEDS VERIFICATION against current Google GenAI documentation in Phase 2]`.
  - Hinglish code-switching accuracy in noisy Indian home/office environments must be empirically tested against a real test set in Phase 4.
- **Abstraction Guarantee:** All Gemini calls live solely inside `apps/backend/providers/gemini/`. No Gemini-specific types leak into the React UI, SQLite schema, or Agent state machine (`ADR-003`).

### 2.4 Automation Stack: Playwright + Windows UIA + Pywinauto + Restricted PyAutoGUI
- **Playwright (Python):** Reliable async browser control, built-in auto-waiting, network/download interception, and isolated `user_data_dir` profiles. Must manage browser binary size (~150–300 MB) during installer design (`DOC-12`).
- **Windows UI Automation (`pywinauto` / `uiautomation`):** Inspects native accessibility trees (Win32, WPF, WinUI, Electron/Chromium with accessibility enabled). Preferred over pixel clicking because it survives DPI scaling (`125%`, `150%`) and window movement.
- **PyAutoGUI:** Strictly a **v1.0 last-resort fallback**, disabled by default, requiring explicit per-task user opt-in and active-window verification because blind coordinate clicks fail when popups steal focus or DPI changes.

### 2.5 Memory & Storage: SQLite + FTS5 (Vector Evaluation Deferred)
- SQLite ships in Python's standard library (check Windows SQLite DLL compile flags in Phase 2 to confirm FTS5 is compiled in—standard Python 3.11+ Windows builds include FTS5, `[VERIFY IN PHASE 2]`).
- Zero extra background daemon RAM, single-file atomic backup/export, and deterministic latency `< 50 ms`.
- Vector search (local ONNX embeddings vs cloud embeddings) is explicitly deferred until the Phase 8 evaluation against concrete Hinglish recall failure metrics (`ADR-004`; production feature `FR-025` is `P2 / v1.1+`).

---

## 3. Preliminary Software Bill of Materials (Licensing Guardrails)

| Category | Candidate Package | Target License Type | Commercial Risk |
| :--- | :--- | :--- | :--- |
| Desktop & UI | Electron, React, TS, Tailwind, Zustand, Framer Motion | MIT | Low |
| Backend Core | FastAPI, Pydantic, Uvicorn, httpx, aiosqlite | MIT / BSD | Low |
| Automation | Playwright, pywinauto, comtypes | Apache-2.0 / BSD / MIT | Low |
| PDF Parsing | `pypdf` / `pdfplumber` *(NOT PyMuPDF AGPL)* | BSD / MIT | **Avoid AGPL** |
| Packaging | Electron Builder, PyInstaller | MIT / GPL-with-bootloader-exception | Verify PyInstaller bootloader notice compliance (`DOC-12`) |

> [!NOTE]
> A full `pip-licenses` and `license-checker` automated scan will be enforced in GitHub Actions CI starting Phase 2 (`DOC-11`).
