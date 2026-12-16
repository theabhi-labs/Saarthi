# Phase 5 Implementation Plan — Voice Intelligence System

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P5-PLAN` |
| **Phase** | Phase 5 — Voice Intelligence System |
| **Revision** | `1.1.0-stage2-corrected` |
| **Baseline** | Local `validate.ps1` Exit `0` on `main` (`0451fc9` + local Phase 4 work); Remote CI failing on `0451fc9` (`Prettier` step) pending push |
| **Approval Gate** | **Awaiting Owner Review & Approval before Stage 3 source code implementation** |

---

## 1. End-to-End Voice & Unified Cancellation Flow

```text
[User PTT Action / Shortcut]
  -> Renderer VoiceOrchestrator (IDLE -> REQUESTING_PERMISSION)
  -> Main Trusted IPC (VOICE_SET_CAPTURE_INTENT -> checks PreferencesStore.voiceInputEnabled -> issues bounded PTT lease)
  -> Renderer getUserMedia({ audio: true }) -> Main setPermissionRequestHandler (Trusted Origin + Main Frame + Audio-Only + Active PTT Lease)
  -> Renderer AudioWorklet Resampler (native rate -> 16 kHz Mono 16-bit PCM, max 45s / 2 MB RAM)
  -> Stop/Release -> Stop MediaStreamTrack + Close AudioWorklet -> 44-byte RIFF/WAVE in RAM -> STOP_RECORDING -> TRANSCRIBING
  -> Preload IPC -> Main WAV/Duration Validation -> Authenticated POST /api/v1/voice/transcribe
  -> FastAPI WAV Re-Validation -> STTProvider (GeminiSTTProvider | MockSTTProvider) -> Editable Transcript (AWAITING_CONFIRMATION)
  -> [User Edits Text -> Confirms Send] -> Existing MainChatBridge POST /api/v1/chat/stream (PROCESSING)
  -> Finalized Sentences (Markdown/Code/URL stripped, <= 300 chars) -> Authenticated POST /api/v1/voice/synthesize
  -> FastAPI TTSProvider (PyWinRT WindowsOneCoreTTSProvider | MockTTSProvider -> in-memory WAV bytes)
  -> Renderer AudioBufferSourceNode Sequential Queue (SPEAKING)
  -> [Esc / Stop Speaking / App Quit] -> Unified VoiceCancellationCoordinator:
       1. Advance monotonic sessionId (drops stale callbacks)
       2. Stop AudioBufferSourceNode & clear bounded playback queue
       3. Stop MediaStreamTracks, close AudioWorklet, revoke Main PTT lease
       4. Abort in-flight VoiceBridge + MainChatBridge HTTP requests
       5. Call POST /api/v1/voice/{sessionId}/cancel & /api/v1/chat/{reqId}/cancel (aborts Gemini stream + PyWinRT IAsyncOperation)
```

---

## 2. Dependencies & Packaging Updates

### Python Backend (`apps/backend/pyproject.toml` & `requirements.lock`)
Add **5 MIT-licensed PyWinRT packages** (for in-process Windows 10/11 OneCore `SpeechSynthesizer`):
- `winrt-runtime` (`4.2.1`, MIT)
- `winrt-Windows.Foundation` (`4!10.0.28000.3231` or latest compatible WinRT 3.2/4.x line tested cleanly with Python 3.12 + MyPy, MIT)
- `winrt-Windows.Foundation.Collections` (MIT)
- `winrt-Windows.Media.SpeechSynthesis` (MIT)
- `winrt-Windows.Storage.Streams` (MIT)

Verification in Stage 3 before proceeding:
1. Run `pip install` into `.venv`, verify `pip-licenses` confirms MIT/permissive licenses (`0` AGPL/GPL), verify `mypy .` passes cleanly with PyWinRT type stubs, and document PyInstaller hidden imports (`winrt.windows.media.speechsynthesis`, `winrt.windows.storage.streams`, `winrt.windows.foundation`) for Phase 7 packaging (`DOC-12`).
2. Add **zero** new npm runtime packages (`apps/desktop` uses built-in Electron session APIs + Chromium Web Audio `AudioWorklet`).

---

## 3. Planned Module & File Changes (Stages 3–11)

### Electron Main, Preload & Shared Contracts (`apps/desktop`)
- `src/shared/contracts.ts`:
  - `UiPreferences` additions: `voiceInputEnabled`, `voiceOutputEnabled`, `voiceLanguage` (`'auto' | 'hi' | 'en'`), `voiceId`, `voiceSpeed` (`0.75–1.5`), `autoSendVoiceTranscript` (`false` default).
  - Strict voice types: `VoiceSessionState` (10 states), `VoiceOption`, `VoiceTranscribePayload`, `VoiceTranscribeResult`, `VoiceSynthesizePayload`, `VoiceSynthesizeResult`, and `IPC_CHANNELS.VOICE_*`.
- `src/main/voicePermissions.ts` & `src/main/index.ts`:
  - Register fail-closed `setPermissionCheckHandler` & `setPermissionRequestHandler` enforcing: trusted origin, main-frame only, audio-only (`mediaTypes === ['audio']`, camera/video denied), active Main-authoritative PTT lease + `PreferencesStore.voiceInputEnabled === true`.
- `src/main/security.ts`:
  - Shared RIFF/WAVE header parser + byte-limit validator (`<= 2_097_152` bytes, `16000 Hz`, `1` channel, `16-bit` PCM, duration consistency `<= 45,000 ms`) in `validateVoiceTranscribePayload`, plus `validateVoiceSynthesizePayload` (`<= 300` chars per TTS request, `0.5–2.0` speed).
- `src/main/voiceBridge.ts`, `src/main/ipc.ts`, `src/main/sidecar.ts`, `src/preload/index.ts`:
  - Main-mediated HTTP transport (`Connection: close`, `agent: false`) integrated with `SidecarSupervisor.beforeStop` (`voiceBridge.cancelAll()` + `chatBridge.cancelAll()`), plus narrow Preload API `window.saarthiDesktop.voice`.

### Python Backend (`apps/backend`)
- `app/voice/audio_validation.py` & `app/voice/schemas.py`: Independent RIFF/WAVE header verification + Pydantic `extra="forbid"` constraints matching Main limits (`<= 2_097_152` bytes, `16000 Hz`, mono, `16-bit`, `<= 45s`).
- `app/voice/sanitizer.py`: Strips Markdown syntax, code blocks (`"code block omitted"`), raw URLs (`"link"`), and internal tokens; splits into bounded `<= 300`-char sentence chunks.
- `app/voice/stt/`: `STTProvider` protocol, `GeminiSTTProvider` (existing `google-genai`, language hints `auto`/`hi`/`en`, `asyncio.Event` cancel), `MockSTTProvider`.
- `app/voice/tts/`: `TTSProvider` protocol, `WindowsOneCoreTTSProvider` (lazy PyWinRT `SpeechSynthesizer`, `AllVoices` enumeration with `hi-IN` -> `en-IN` -> `en-US` fallback & honest missing-Hindi-pack reporting, in-memory WAV stream, `10s` timeout & WinRT operation cancel), `MockTTSProvider`.
- `app/api/voice.py`: Authenticated endpoints (`/api/v1/voice/voices`, `/api/v1/voice/transcribe`, `/api/v1/voice/synthesize`, `/api/v1/voice/{session_id}/cancel`) enforcing `verify_loopback_host`, `verify_bearer_auth`, and `accepting_requests`.

### Renderer Engine & UI (`apps/desktop/src/renderer/`)
- `src/renderer/voice/voiceStateMachine.ts`: Deterministic 10-state FSM + `VALID_VOICE_TRANSITIONS` + monotonic `sessionId`.
- `src/renderer/voice/audioCapture.ts`: Explicit Web Audio `AudioWorklet` 16 kHz mono 16-bit resampler + RIFF/WAVE builder + `MediaStreamTrack.stop()` cleanup.
- `src/renderer/voice/audioPlayback.ts`: Bounded `AudioBufferSourceNode` sentence queue with instant `stop()` barge-in.
- `src/renderer/stores/useVoiceStore.ts`, `ChatWorkspace.tsx`, `ChatComposer.tsx`, `VoiceUiPanel.tsx`, `SaarthiOrb.tsx`, `SettingsView.tsx`: PTT controls, editable transcription bar (`Confirm` / `Edit` / `Discard`), Stop Speaking (`Esc`), Voice Settings tab (real installed OS voices, language selector, speed slider, mic permission status, privacy tier disclosure).

---

## 4. Remaining Risks & Mandatory Acceptance Tests

### Remaining Risks
1. **Windows Hindi Speech Pack Availability:** Systems without the Windows `hi-IN` OneCore speech pack installed fall back to `en-IN` (`Microsoft Heera`/`Ravi`) — Devanagari Hindi pronunciation under `en-IN` is accented and limited; mitigated via honest Settings UI detection + install guidance for Windows Speech Settings.
2. **PyInstaller Binary Collection (`winrt-*`):** PyWinRT `.pyd` bindings require explicit hidden-import hooks when Phase 7 packaging runs.
3. **Cloud Tier Ambiguity (`OQ-01`):** Until `OQ-01` settles free/BYOK vs managed tier, Gemini API audio data-use disclosure must reflect active user tier.
4. **Remote CI Sync:** Local commits and fixes must be pushed cleanly to `origin/main` and verified green in `Saarthi Windows CI`.

### Acceptance Tests Required Before Phase 5 Sign-Off
1. **Permissions Security Suite:** Rejects untrusted origin, iframe/subframe, camera/video (`mediaTypes: ['video']`), missing `voiceInputEnabled`, and unleased `getUserMedia` calls.
2. **Audio Validation & Zero-Persistence Suite:** Rejects bad RIFF magic bytes, `44100 Hz` / stereo / 8-bit WAVs, `> 2 MB` payloads, `> 45s` or mismatched duration metadata identically in Main and FastAPI; asserts zero `.wav` files written on disk.
3. **10-State Voice FSM & Unified Barge-In Suite:** Tests all allowed/disallowed transitions, overlapping session rejection, Stop Speaking / `Esc` aborting playback + active `/synthesize` + `/chat/stream` + `/transcribe` + revoking mic tracks + ignoring stale `sessionId` events, and `before-quit` clean shutdown.
4. **End-to-End Integration & Hardware Benchmark:** Real FastAPI loopback E2E (`MockSTTProvider` + `MockTTSProvider` + `MockAIProvider`) + PyWinRT live synthesis sanity + manual live mic Hindi/English/Hinglish test + CPU/RAM telemetry (`<= 400 MB` target / `<= 500 MB` hard ceiling) across idle, recording, transcribing, and speaking states.
