# Phase 5 Architecture Decisions — Voice Intelligence System

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P5-ADR` |
| **Phase** | Phase 5 — Voice Intelligence System |
| **Revision** | `1.1.0-stage2-corrected` |
| **Status** | Revised Stage 2 Proposal for Owner Approval (**No Code Implemented Yet**) |
| **Aligned With** | `DOC-04`, `DOC-05`, `DOC-07`, `DOC-08`, `DOC-10`, `ADR-002`, `ADR-003` |

---

## 1. Stage 1 Repository & CI Audit (Corrected)

### 1.1 Git Checkout & GitHub Actions Verification
Verified directly on the local checkout:
- **`git remote -v`:** `origin https://github.com/theabhi-labs/Saarthi.git` (`fetch` & `push`).
- **`git branch -vv`:** `* main 0451fc9 [origin/main] first commit`.
- **GitHub Actions Status (Commit `0451fc9`):** Workflow **`Saarthi Windows CI`** Run `49732930942` completed with **`conclusion = failure`**:
  - `Backend & Repo Hygiene (Windows)`: `success`
  - `Desktop (Windows)`: `failure` (Step 8: `Format check (Prettier)`).
- **Local Working Tree Status:** Subsequent Phase 4 hardening/live-Gemini updates sit uncommitted locally on top of `0451fc9` and pass `.\scripts\validate.ps1` (`exit 0`: `32/32` Vitest, `26/26` Pytest, Prettier clean). **Remote GitHub Actions CI has NOT yet passed and remains pending a clean push + workflow run.** *(Earlier Phase 4 notes claiming "no Git remote configured" were inaccurate for this checkout and are corrected here.)*

### 1.2 Security Entry Gate
- `TRACKED_NON_TEMPLATE_ENV = 0`, `EXAMPLE_NONEMPTY_KEY = False`, `EXAMPLE_SECRET_MATCH = False`.
- `apps/backend/.env` is present and verified gitignored (`git check-ignore -q`).
- **Key Rotation Status:** **NOT VERIFIED** — cannot confirm externally whether the developer rotated the previously `.env.example`-placed key in Google AI Studio without owner confirmation.

---

## 2. Provider Comparison & Architecture Decisions

### 2.1 Speech-to-Text (STT) — `ADR-P5-01`

| Criterion | **Gemini Multimodal Audio Input (`google-genai`, Selected)** | **Google Cloud STT V2 (Chirp 3)** | **Local Whisper (`faster-whisper`)** |
| :--- | :--- | :--- | :--- |
| **Hindi / Hinglish** | Multilingual audio understanding across Hindi, English, and Hinglish code-switching. Tested locally (`audio/wav` `174 KB` -> `"Namaste Sarthi..."` in `12.86s`, `138` tokens via `gemini-3.5-flash-lite`). | Strong multilingual & Chirp 3 multi-lang (`hi-IN`, `en-IN`). | Variable Hinglish on small models; large models exceed RAM budget. |
| **Interaction Model** | Bounded PTT WAV clip transcribed cleanly upon stop (`no mid-speech streaming captions`). Mandatory **editable Confirmation UI (`AWAITING_CONFIRMATION`)** mitigates mixed-script noise before sending to LLM. | Real-time gRPC `StreamingRecognize` interim captions. | Local chunked inference (`1–4s+` CPU latency). |
| **Auth & Billing** | **Reuses existing `GEMINI_API_KEY` + `google-genai==3.10.0`**. | Requires separate GCP Project, Billing Account, IAM Service Account (`GOOGLE_APPLICATION_CREDENTIALS`). ~$0.016/min. | Offline. |
| **Dependencies & RAM** | Zero extra STT packages (`0` C extensions, `0` local model weights). | Adds `google-cloud-speech` + gRPC Cython wheels. | Adds `ctranslate2` + `400 MB–1.5 GB+` RAM. |

---

### 2.2 Text-to-Speech (TTS) & Windows OneCore Runtime Ownership — `ADR-P5-02`

#### Comparative Analysis of Windows OneCore Integration Mechanisms

| Criterion | **Option A: PyWinRT Python Packages (`winrt-Windows.Media.SpeechSynthesis`, Selected)** | **Option B: Small Native C#/WinRT Helper EXE (or PowerShell Subprocess)** | **Option C: Electron Main N-API C++ Addon / Web `speechSynthesis`** |
| :--- | :--- | :--- | :--- |
| **Exact Mechanism** | Official **PyWinRT** bindings (`winrt-runtime`, `winrt-Windows.Foundation`, `winrt-Windows.Foundation.Collections`, `winrt-Windows.Media.SpeechSynthesis`, `winrt-Windows.Storage.Streams`) executing WinRT async synthesis natively inside the Python 3.12 FastAPI sidecar. | Separate C# executable (requires `.NET SDK` build in CI + `+60 MB` self-contained runtime or host `.NET` dependency + second signed EXE) **OR** spawning `powershell.exe` `.NET WindowsRuntime` per turn (`~400–650 ms` cold CLR startup tax measured at `632 ms`). | Node-API WinRT C++ addon (`node-gyp` + VS C++ Build Tools + ABI rebuild per Electron major) **OR** Chromium `window.speechSynthesis` (limited to Win32 SAPI5 `David`/`Zira`, hides OneCore `en-IN`/`hi-IN` voices, fragile OS `cancel()` state). |
| **Additional Dependencies** | **Yes — 5 MIT-licensed PyWinRT pip packages** pinned in `requirements.lock` (`winrt-runtime`, `winrt-Windows.Media.SpeechSynthesis`, `winrt-Windows.Storage.Streams`, plus WinRT Foundation bases). Binary `cp312-win_amd64` wheels on PyPI; MyPy stubs included. | `.NET SDK` build toolchain (C#) or OS PowerShell 5.1 child processes. | C++ build tools (`node-gyp`) or limited SAPI5 browser API. |
| **PyInstaller Packaging (`DOC-12`)** | Supported via explicit `--hidden-import=winrt.windows.media.speechsynthesis --hidden-import=winrt.windows.storage.streams` / `collect_submodules` in PyInstaller `--onedir`. | Separate binary to package and Authenticode-sign. | Native `.node` ABI rebuild hazards. |
| **Cancellation & Cleanup** | Direct in-process `asyncio` task cancellation calling WinRT `IAsyncOperation.cancel()` + `10s` per-sentence timeout + in-memory `DataReader` WAV extraction (**0 child processes, 0 disk files**). | Requires killing child EXE/PowerShell process trees on every barge-in. | `window.speechSynthesis.cancel()` does not reliably clean queued OS buffers on Windows. |
| **Windows 10 / 11 Compatibility** | Works natively on supported Windows 10 (1903+) and Windows 11 builds via OS WinRT Speech Runtime. Uses only system-installed voices via `SpeechSynthesizer.AllVoices`. | Works on Win 10/11 (PowerShell/C#). | WinRT addon also Win10/11; SAPI5 lacks OneCore voices. |

**Decision (`ADR-P5-02`):**
- Select **Option A: PyWinRT (`winrt-Windows.Media.SpeechSynthesis` + `winrt-Windows.Storage.Streams`, MIT License)** behind the abstract `TTSProvider` protocol (`apps/backend/app/voice/tts/base.py`), loaded lazily on first voice synthesis/enumeration request (`~0 MB` idle impact when voice output is off), with `MockTTSProvider` for deterministic CI tests.
- **Voice Discovery & Hindi Honesty:** `list_voices()` enumerates `SpeechSynthesizer.AllVoices` dynamically (`en-US`, `en-IN` Microsoft Heera/Ravi, and `hi-IN` only when the user installs Microsoft's Windows Hindi Speech language feature). Settings UI clearly reports OS availability without fabricating unavailable Hindi voices.
- **Google Cloud TTS (`Chirp 3: HD` / `Neural2`) Note:** Deferred as an optional post-`OQ-01` adapter because it requires separate GCP Service Account credentials (`GOOGLE_APPLICATION_CREDENTIALS`) and GCP billing.

---

## 3. Hardened Microphone Permission & Audio Validation (`ADR-P5-03`)

### 3.1 Electron Main Permission Enforcement (Fail-Closed Default)
Both Electron session handlers MUST be configured in Main (`apps/desktop/src/main/voicePermissions.ts`):
- **`session.defaultSession.setPermissionCheckHandler`** & **`setPermissionRequestHandler`**: Return `false` / `callback(false)` by default unless ALL conditions hold:
  1. **Trusted Origin:** Requesting URL matches Saarthi's trusted origin (`isTrustedIpcSender(..., devOrigin, bundledIndexPath)`).
  2. **Main Frame Only:** Request originates exclusively from `details.isMainFrame === true` / `webContents.mainFrame` (reject subframes/iframes).
  3. **Audio-Only Media (`camera` Denied):** `permission === 'media'` AND `details.mediaTypes` strictly equals `['audio']` (`length === 1 && mediaTypes[0] === 'audio'`). Video/camera requests and all unrelated permissions (`geolocation`, `notifications`, `display-capture`, `midi`, etc.) are unconditionally denied.
  4. **Main-Authoritative PTT Authorization Lease:** Electron Main verifies `voiceInputEnabled === true` directly from Main's `PreferencesStore` AND checks an active, short-lived PTT capture authorization lease granted solely by the trusted IPC channel `VOICE_SET_CAPTURE_INTENT` (never trusting Renderer boolean flags alone).

### 3.2 End-to-End Resampling & 3-Layer Audio Validation Pipeline
1. **Renderer Capture & Resampling (`COMP-FE-UI`):** `AudioWorkletNode` (`AudioContext`) receives Chromium microphone stream (`echoCancellation: true`, `noiseSuppression: true`, `channelCount: 1`), resamples from native device sample rate (`44.1 / 48 kHz`) to **exact `16,000 Hz`, mono, signed `16-bit` little-endian PCM**, prepends a standard **44-byte RIFF/WAVE header**, and stores audio strictly in volatile RAM bounded to **`45 seconds` (`1,440,044 bytes`)** and **`<= 2 MB` (`2,097,152` bytes hard limit)**. Tracks are immediately stopped (`track.stop()`) on release/cancel/error/unmount.
2. **Electron Main Validation (`COMP-FE-MAIN`):** `validateVoiceTranscribePayload` rejects any payload > `2,097,152` decoded bytes, validates base64 encoding, parses & checks the 44-byte RIFF/WAVE header (`ChunkID=="RIFF"`, `Format=="WAVE"`, `AudioFormat==1`, `NumChannels==1`, `SampleRate==16000`, `BitsPerSample==16`, valid `data` subchunk size matching byte length), rejects inconsistent `durationMs` metadata (`> 500 ms` discrepancy or `> 45000 ms`), and never writes audio to disk or logs.
3. **FastAPI Independent Re-Validation (`COMP-BE-API`):** Pydantic schemas (`extra="forbid"`) + Python `audio_validation.py` independently re-verify exact RIFF/WAVE headers, `16000 Hz` mono `16-bit` PCM encoding, byte size (`<= 2_097_152`), and PCM-to-duration consistency before passing audio to `STTProvider`, returning HTTP `422` cleanly on mismatch.

---

## 4. Privacy & Cloud Data Governance Disclosure (`ADR-P5-04`)

- Microphone capture runs **strictly on explicit Push-to-Talk user activation** — zero background listening, zero startup capture, zero wake-word detection.
- Saarthi writes **zero raw audio recordings to local disk** (`0` `.wav`/`.webm` temp files) and excludes all audio payloads and credentials from application logs and crash/error reports.
- During a PTT transcription turn, the bounded `16 kHz` `audio/wav` clip is transmitted over TLS to **Google's Gemini API** solely for Speech-to-Text transcription.
- **Tier-Specific Cloud Retention:** Provider-side retention, abuse monitoring logs, and model-training exclusions depend strictly on the configured **Google Gemini Developer API account & billing tier** (e.g., under paid Gemini API billing terms, Google documents prompts/media are not used to train models while safety/abuse logs may be retained up to 55 days; unpaid free-tier AI Studio usage may carry broader review/training terms under Google Terms of Service). Because **`OQ-01`** remains unresolved, onboarding and Settings Privacy display a clear, tier-accurate disclosure rather than making blanket non-retention claims.

---

## 5. Unified Cancellation & Barge-In Lifecycle (`ADR-P5-05`)

One centralized cancellation sequence (`VoiceCancellationCoordinator`) handles **Stop Speaking**, **Cancel Transcription**, **Esc**, overlapping PTT start, or **app shutdown (`before-quit`)**:
1. Seal/advance monotonic `sessionId` (`voice_{uuid}`) and set FSM to `INTERRUPTED` -> `IDLE` (dropping any late asynchronous callbacks belonging to superseded sessions).
2. Immediately invoke `AudioBufferSourceNode.stop()` and purge bounded Web Audio playback queues (`<= 300 chars` per synthesized sentence chunk, strict single-speaker serialization; capture & playback are mutually exclusive).
3. Immediately call `MediaStreamTrack.stop()`, disconnect `AudioWorkletNode`, close capture `AudioContext`, and revoke Main's PTT permission lease (`VOICE_SET_CAPTURE_INTENT({ active: false })`).
4. Abort all in-flight Main `AbortController` / HTTP sockets across **both `MainChatBridge` AND `VoiceBridge`**.
5. Invoke authenticated backend cancellation (`POST /api/v1/voice/{session_id}/cancel` and `POST /api/v1/chat/{request_id}/cancel` with `Connection: close`), causing FastAPI to trigger `asyncio.Event` cancellations (closing upstream Gemini HTTP calls and cancelling active PyWinRT `SpeechSynthesizer` `IAsyncOperation` handles).
