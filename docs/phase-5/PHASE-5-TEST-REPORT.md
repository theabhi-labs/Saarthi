# Saarthi — Phase 5 Test & Verification Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P5-TEST-REPORT` |
| **Date** | 2026-12-16 |
| **GitHub Actions CI Run** | [`49745347788`](https://github.com/theabhi-labs/Saarthi/actions/runs/49745347788) (`250dd490799f4fdb88f1248bab2d05dff28802f4`) — **`completed / success`** |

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
## 3. GitHub Actions CI Run Verification (`250dd49`)

- **Run URL:** https://github.com/theabhi-labs/Saarthi/actions/runs/49745347788
- **Commit SHA:** `250dd490799f4fdb88f1248bab2d05dff28802f4` (`main`)
- **Overall Result:** `completed` / **`success`**
- **Jobs Executed:**
  1. **Desktop (Windows):** `completed / success` — Setup Node 22 + Python 3.12 `.venv`, `ESLint`, `Prettier format:check`, `tsc --noEmit`, `Vitest` (46/46 incl. E2E), `npm run build`, `npm audit`.
  2. **Backend & Repo Hygiene (Windows):** `completed / success` — Locked `requirements.lock` install, `Ruff check`, `Ruff format check`, `MyPy strict`, `Pytest` (33/33), `pip-licenses`, `scripts/validate_repo.py`.

---

## 4. Physical Microphone Interactive Checklist (Hardware: Realtek Microphone Array / Mivi Headset)

**Environment:** `Microsoft Windows 11 Home Single Language 10.0.26300 64-bit`, `AMD Ryzen 5 5500U`, `5.85 GB` usable RAM, `Microphone Array (Realtek(R) Audio)` & `Headset (Mivi Roam 2 Hands-Free)`.  
**Live Launch Check:** `.\scripts\dev.ps1` launched Vite (`127.0.0.1:5173`), `4` Electron processes, and `2` Python sidecar processes cleanly and exited with `0` orphan processes on `CloseMainWindow()`.

Because this audit ran inside a non-interactive CLI assistant turn without live human voice input into the physical GUI window, the 11 interactive hardware checks remain **NOT EXECUTED** pending an interactive human speaker test:

| # | Interactive Physical Microphone Check | Status | Coverage Elsewhere |
| :--- | :--- | :--- | :--- |
| 1–2 | Explicit PTT mic prompt only on activation + live OS denial error | **NOT EXECUTED (Human GUI)** | Unit-tested in `voicePermissions` & mocked `NotAllowedError` (`voice-permissions-and-validation.test.ts`, `voice-state-and-playback.test.ts`). |
| 3–5 | Physical mic capture -> stop releases hardware tracks -> 16 kHz mono 16-bit WAV | **NOT EXECUTED (Human Mic)** | Unit-tested with mocked `AudioWorkletNode` & track `stop()` spies + canonical WAV validator. |
| 6–9 | Live human voice (English + Hindi/Hinglish) -> Gemini STT -> edit confirm -> Gemini chat | **NOT EXECUTED (Human Mic)** | Verified Gemini STT with EN & Hindi/Hinglish WAVs synthesized via WinRT (`task-1473`), plus UI edit/confirm flow (`voice-ui-and-e2e.test.tsx`). |
| 10 | Live speaker TTS playback + `Stop Speaking` / `Esc` interruption | **NOT EXECUTED (Human Audio)** | Verified real WinRT WAV synthesis + mocked `VoiceAudioPlayer.stop()` cancellation. |
| 11 | Repeated live GUI PTT activations, cancellations & app shutdown cleanup | **PARTIAL (`dev.ps1` launch + clean exit `0` verified; repeated live mic UI clicks NOT EXECUTED)** | Repeated state cycles covered in Vitest + clean `CloseMainWindow()` teardown verified. |

---

## 5. Final Verdict

**Verdict: APPROVED WITH DOCUMENTED LIMITATIONS**

All code, security controls, local validations (`46/46` Vitest, `33/33` Pytest), remote Windows CI (`49745347788`), WinRT TTS, Gemini STT (when upstream model available), and memory/shutdown checks pass. Interactive physical microphone verification (#1–#11 above) and host `hi-IN` OneCore TTS voice installation remain documented prerequisites for unconstrained voice sign-off.
