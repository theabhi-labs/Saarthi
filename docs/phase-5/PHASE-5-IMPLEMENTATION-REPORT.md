# Saarthi — Phase 5 Implementation Report
## Voice Intelligence System

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P5-IMPL-REPORT` |
| **Date** | 2026-12-16 |
| **Milestone** | Phase 5: Voice Intelligence System |
| **Baseline Commit** | `8953df0` (`origin/main`, Windows CI run `49738838316` green) |
| **Stage 2 Approval** | `1.1.0-stage2-corrected` |
| **Phase 5 Status** | Implemented & Locally Verified (Live Hardware Mic Push-to-Talk Pending Interactive Manual Trial) |

---

## 1. Executive Summary

Phase 5 adds Push-to-Talk voice input (English, Hindi Devanagari/Roman, and Hinglish) and offline sentence-bounded spoken replies to **Saarthi** while preserving every Phase 1–4 architectural and zero-trust security boundary:

- **Audio Capture (`apps/desktop/src/renderer/voice/audioCapture.ts` + `public/worklets/saarthi-pcm-processor.js`):** Web Audio `AudioWorklet` captures mono PCM strictly during an active Push-to-Talk gesture, resamples to canonical `16,000 Hz` mono `16-bit` PCM WAV in RAM (`<= 45s`, `<= 2 MiB`), enforces `'self'` CSP (`zero blob:` URLs), and tears down every `MediaStreamTrack` and `AudioContext` immediately on stop, cancel, error, or unload.
- **Authoritative Electron Main Permission Gate (`apps/desktop/src/main/voicePermissions.ts`):** Uses Electron's `setPermissionCheckHandler` (`details.mediaType`) and `setPermissionRequestHandler` (`details.mediaTypes`), granting audio-only `media` strictly when origin is trusted, `isMainFrame` is true, `PreferencesStore.voiceInputEnabled` is true, and an active WebContents-bound PTT lease holds (automatically revoked on expiry, stop, cancel, or `webContents` `destroyed`).
- **Authenticated Main-to-Sidecar Voice Bridge (`apps/desktop/src/main/voiceBridge.ts` + `apps/backend/app/api/voice.py`):** Exposes `/api/v1/voice/voices`, `/api/v1/voice/transcribe`, `/api/v1/voice/synthesize`, and `/api/v1/voice/{session_id}/cancel` exclusively over loopback `127.0.0.1` with session Bearer token authentication. All audio payloads undergo 3-layer validation (Renderer, Main `validateVoiceTranscribePayload`, and FastAPI `decode_and_validate_wav`).
- **Speech-to-Text (`apps/backend/app/voice/stt/gemini_stt.py`):** Implements `GeminiSTTProvider` behind `STTProvider` using the pinned `google-genai` SDK (`gemini-3.5-flash-lite` default).
- **Local Text-to-Speech (`apps/backend/app/voice/tts/windows_oncore.py`):** Implements `WindowsOneCoreTTSProvider` behind `TTSProvider` via lazy-loaded PyWinRT (`3.2.1` MIT) targeting Windows 10/11 `Windows.Media.SpeechSynthesis.SpeechSynthesizer` with bounded chunks (`<= 300 chars`), `10s` per-chunk timeout, `op.cancel()` abort propagation, and explicit `hi-IN` missing fallback reporting.
- **Voice UI & Unified Barge-In (`useVoiceStore`, `VoiceUiPanel`, `SaarthiOrb`, `ChatWorkspace`, `SettingsView`):** Implements the typed 10-state machine (`IDLE`, `REQUESTING_PERMISSION`, `LISTENING`, `STOPPING_RECORDING`, `TRANSCRIBING`, `AWAITING_CONFIRMATION`, `PROCESSING`, `SPEAKING`, `INTERRUPTED`, `ERROR`), editable transcript confirmation before sending, serialized sentence-queue TTS playback (`VoiceAudioPlayer` generation guards), and immediate `Esc` / `Stop Speaking` interruption across playback, chat streaming, Main leases, and backend tasks.

---

## 2. Architecture & Component Changes

### Desktop (`apps/desktop`)
| Layer | Files Modified / Created | Key Responsibility |
| :--- | :--- | :--- |
| **Shared Contracts** | `src/shared/contracts.ts` | Added `VoiceSessionState` (10 states), `VoiceLanguage`, voice preference fields (`DEFAULT_UI_PREFERENCES`), `IPC_CHANNELS.VOICE_*`, `SaarthiDesktopApi.voice`. |
| **Electron Main** | `src/main/voicePermissions.ts`, `src/main/voiceBridge.ts`, `src/main/security.ts`, `src/main/preferences.ts`, `src/main/ipc.ts`, `src/main/index.ts` | Main-authoritative PTT lease + Win permission handlers, Main-side RIFF/WAVE header validator, authenticated loopback HTTP voice client, clean app-quit & reload lease teardown. |
| **Preload** | `src/preload/index.ts` | Added narrow `window.saarthiDesktop.voice` API (`setCaptureIntent`, `getVoices`, `transcribe`, `synthesize`, `cancel`); zero secrets or generic proxies exposed. |
| **Renderer Core** | `src/renderer/services/desktopBridge.ts`, `src/renderer/voice/voiceStateMachine.ts`, `src/renderer/voice/audioCapture.ts`, `src/renderer/public/worklets/saarthi-pcm-processor.js`, `src/renderer/voice/speechSanitizer.ts`, `src/renderer/voice/audioPlayback.ts`, `src/renderer/stores/useChatStore.ts`, `src/renderer/stores/useVoiceStore.ts` | Strict `'self'` AudioWorklet capture & 16 kHz PCM encoder, Markdown/code speech sanitizer, generation-guarded `VoiceAudioPlayer`, serialized streaming TTS queue, unified barge-in. |
| **Renderer UI** | `src/renderer/components/assistant/SaarthiOrb.tsx`, `src/renderer/features/voice-ui/VoiceUiPanel.tsx`, `src/renderer/components/chat/ChatComposer.tsx`, `src/renderer/components/chat/ChatWorkspace.tsx`, `src/renderer/components/settings/SettingsView.tsx`, `src/renderer/hooks/useKeyboardShortcuts.ts`, `src/renderer/App.tsx` | Live PTT button (`Ctrl+Shift+M`), RMS meter, editable transcript review bar, `Stop Speaking` / `Esc` interruption controls, Settings Voice tab (`en-IN` fallback notice, Test Voice), Phase 3 preview fallback preserved in browser-only tests. |

### Backend (`apps/backend`)
| Layer | Files Modified / Created | Key Responsibility |
| :--- | :--- | :--- |
| **Dependencies & Config** | `pyproject.toml`, `requirements.lock`, `app/core/config.py` | Pinned `winrt-Windows.* == 3.2.1` packages (`53` locked packages total); added `voice_stt_provider`, `voice_tts_provider`, `voice_request_timeout_seconds`. |
| **Voice Subsystem** | `app/voice/__init__.py`, `app/voice/schemas.py`, `app/voice/audio_validation.py`, `app/voice/sanitizer.py`, `app/voice/provider_factory.py`, `app/voice/stt/*`, `app/voice/tts/*` | `STTProvider`/`TTSProvider` interfaces, 16 kHz mono 16-bit PCM WAV chunk parser & duration tolerance validation, Markdown/URL speech sanitizer, `GeminiSTTProvider`, `WindowsOneCoreTTSProvider`, mock providers. |
| **API & Lifecycle** | `app/api/voice.py`, `app/main.py` | Authenticated `/api/v1/voice/*` endpoints, per-session cancellation tracking in `app.state.active_voice_sessions`, coordinated shutdown cancellation. |

---

## 3. Honest Windows OneCore Language Support Behavior

Verification on the Windows 11 development host (`py -3.12`) via PyWinRT `SpeechSynthesizer.all_voices` enumerated **5 voices**:
- `en-US`: Microsoft David, Microsoft Zira, Microsoft Mark
- `en-IN`: Microsoft Heera, Microsoft Ravi
- **`hi-IN`: Not installed on host (`0` voices)**

When `language_hint="hi"` or `"auto"` text requiring Hindi fallback is synthesized without an installed `hi-IN` pack, `WindowsOneCoreTTSProvider` explicitly sets `fallback_used=True` and returns a transparent `fallback_reason` selecting `en-IN` (or `en-US` fallback) rather than silently hiding missing Hindi voice packs. This notice is rendered in both Settings > Voice and the Voice panel.

---

## 4. Resource & Performance Measurements

Measured directly on the Windows 10/11 target baseline (`electron` built bundle + supervised Python `uvicorn` sidecar):

| Measurement Scenario | Electron Procs WS (Priv) | Python Sidecar Procs WS (Priv) | Combined Working Set | Notes vs Targets |
| :--- | :--- | :--- | :--- | :--- |
| **Startup (`T+3s`, warm load)** | `385.4 MB` (`459.8 MB`) | `72.1 MB` (`54.4 MB`) | **`457.5 MB`** | Within `500 MB` hard ceiling (`T+3s` initial Chromium startup peak). |
| **Idle Warm (`T+8s`, voices enumerated)** | `360.0 MB` (`356.8 MB`) | `72.1 MB` (`54.4 MB`) | **`432.1 MB`** (`411.1 MB` priv) | Within `500 MB` hard ceiling; `+32.1 MB` above Phase 1 `400 MB` aspirational Chromium idle target (matching Phase 4 baseline). |
| **Sidecar PyWinRT Delta (Isolated)** | — | `77.2 MB` -> `78.5 MB` | **`+1.3 MB` WinRT delta** | Measured before vs after `list_voices()` + real Windows OneCore `synthesize()` WAV generation. |
| **Post-Exit Process Cleanup** | `0` procs | `0` procs | **`0` orphan processes** | Verified `CloseMainWindow()` exited cleanly with zero remaining child Electron/Python processes and `0` `.wav` files created in repo. |

Observed live cloud/local voice timings:
- **Windows OneCore TTS (3.6–4.0s phrase):** `0.12s – 0.18s` local WAV generation.
- **Gemini Live Network STT (`gemini-3.5-flash-lite`, ~115–127 KB 16 kHz WAV):** `15.99s – 16.53s` over test network (handled inside `voice_request_timeout_seconds = 25.0s` backend / `30.0s` Main bridge timeout, with clear `"Transcribing..."` and cancel controls).

---

## 5. Known Limitations & Remaining Scope Boundaries

1. **Interactive Microphone Hardware Capture:** Live audio hardware capture via a physical Windows microphone device (`navigator.mediaDevices.getUserMedia`) requires interactive manual desktop testing; automated tests cover `AudioWorklet` PCM resampling, WAV encoding, hardware release, Main permission gates, and `GeminiSTTProvider` cloud transcription (fed via real synthesized Windows OneCore WAVs) separately.
2. **Longer STT Network Latency:** Standard non-streaming Gemini file upload/inline audio transcription exhibits ~16s roundtrip latency on the measured connection; streaming microphone audio to Gemini Live API remains future optimization work if interactive UX warrants it.
3. **Out-of-Scope Items Preserved Unchanged:** Zero always-on wake words, zero raw audio disk persistence, zero SQLite conversation/memory persistence, zero agent/automation tools, zero billing/API key UI (`OQ-01..OQ-04` preserved open).
