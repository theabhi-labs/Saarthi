# Saarthi — Phase 5 Test & Verification Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P5-TEST-REPORT` |
| **Date** | 2026-12-16 |
| **Milestone** | Phase 5: Voice Intelligence System |

---

## 1. Automated Verification Summary (`.\scripts\validate.ps1`)

All validation stages exited **0**:

| Layer | Command / Check | Scope & Mode | Result |
| :--- | :--- | :--- | :--- |
| **Frontend Lint & Format** | `eslint .` + `prettier --check` | Main + Preload + Renderer + Tests (`strictTypeChecked`) | **PASSED (0 errors)** |
| **Frontend TypeScript** | `tsc --noEmit` (4 configs) | `main`, `preload`, `renderer`, `tests` | **PASSED (0 errors)** |
| **Frontend Unit & E2E** | `vitest run` (`8 files, 46 tests`) | Mock UI/Hardware + Real Main-to-FastAPI Sidecar E2E (`MockAIProvider`/`MockSTTProvider`/`WindowsOneCoreTTSProvider`) | **PASSED (46/46)** |
| **Frontend Bundle** | `npm run build` (`vite build`) | Verified `dist/renderer/worklets/saarthi-pcm-processor.js` built cleanly | **PASSED** |
| **Frontend Security Audit** | `npm audit --audit-level=high` | 343+ npm packages | **PASSED (0 high+ vulns)** |
| **Backend Lint & Typecheck** | `ruff check`, `ruff format --check`, `mypy .` | 43 Python files (`strict`) | **PASSED (0 errors)** |
| **Backend Tests** | `pytest` (`33 tests`) | WAV validation, Sanitizer, Auth, AI Providers, Voice API, **Real WinRT Windows OneCore synthesis (`test_real_windows_oncore_winrt_...`)** | **PASSED (33/33, 0 skipped)** |
| **License & Repo Hygiene** | `pip-licenses` (51 pkgs) + `scripts/validate_repo.py` | AGPL check + secret/boundary scan | **PASSED** |

---

## 2. Live Provider & Hardware Verification Matrix

Distinguishing automated mock harnesses from real OS and cloud verification:

| Capability Tested | Verification Type | Result & Observed Measurements |
| :--- | :--- | :--- |
| **Electron Permission Handlers (`mediaType`/`mediaTypes`, Origin, Frame, PTT Lease)** | Unit Test (`voice-permissions-and-validation.test.ts`) | Verified fail-closed defaults, video/iframe/wrong-origin denial, TTL expiry, and `destroyed` cleanup. |
| **3-Layer WAV Bounds (`16kHz`, Mono, `16-bit`, `<= 45s`, `<= 2MB`)** | Unit Test (Desktop TS + FastAPI Pytest) | Verified malformed headers, wrong sample rates, oversized files, and duration mismatches rejected cleanly. |
| **Push-to-Talk -> Review/Edit -> Stream -> Stop Speaking Cancellation Race** | Mocked UI Flow (`voice-ui-and-e2e.test.tsx`) | Verified editable transcript, immediate playback/task abort, and stale post-cancel STT discard cleanly. |
| **MainVoiceBridge -> Real Local FastAPI -> Windows OneCore WinRT** | **Live Sidecar E2E** (`voice-ui-and-e2e.test.tsx` + `test_voice.py`) | Enumerated real Windows 11 voices (`5` voices), generated valid `RIFF` WAV speech audio, confirmed `hi-IN` absent fallback flag (`en-IN`). |
| **Live Gemini STT (`GeminiSTTProvider`)** | **Live API Verification** (local ignored `.env` `GEMINI_API_KEY`, `gemini-3.5-flash-lite`) | - **EN WAV (3.60s / 115,308 B):** TTS `0.18s`, Gemini STT `15.99s`, `lang=en`, `'Hello, Sarty. What is the weather today?'`<br>- **HI/Hinglish via `en-IN` Fallback WAV (3.99s / 127,660 B):** TTS `0.12s`, Gemini STT `16.53s`, `lang=hi`, `'नमस्ते साथी, आज का मौसम कैसा है?'`<br>- **Invalid Key Check:** Cleanly raised `INVALID_CREDENTIALS` (`HTTP 401`) without key leak. |
| **Live Launched Electron + Sidecar Memory & Clean Shutdown** | **Live Process Tree Benchmark** | `T+3s`: `457.5 MB`; `T+8s` Warm Idle: `432.1 MB` (`360.0 MB` Electron + `72.1 MB` Python; `411.1 MB` priv). `CloseMainWindow()` exited with `0` orphan procs & `0` `.wav` files on disk. |
| **Physical Microphone Hardware Capture (`getUserMedia` + `AudioWorklet`)** | **NOT EXECUTED Live** (covered with mocked `MediaStream` / `AudioWorkletNode` in `voice-state-and-playback.test.ts`) | Requires interactive desktop session with a physical microphone input device. |
| **Remote GitHub Actions CI Run (Phase 5 Changes)** | **PENDING PUSH** (Phase 4 commit `8953df0` verified green in run `49738838316`) | Phase 5 commits run on next push to `origin/main`. |
