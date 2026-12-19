# Saarthi — Phase 5 Security & Privacy Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P5-SEC-REPORT` |
| **Date** | 2026-12-16 |
| **Milestone** | Phase 5: Voice Intelligence System |

---

## 1. Security Entry Gate Verification

- Tracked files contain zero credentials (`scripts/validate_repo.py` passed).
- `.env` files are strictly gitignored; `.env.example` holds placeholder metadata only.
- Previously exposed Phase 4 credential rotation remains tracked with owner confirmation (`GEMINI_API_KEY` loaded solely by local ignored backend `.env`).
- Verified zero `.env`, `.wav`, `.mp3`, `.sqlite`, or `.db` files tracked in Git (`git ls-files`) on commit `250dd490799f4fdb88f1248bab2d05dff28802f4` and confirmed remote CI secret-free hygiene passed in GitHub Actions run [`49745347788`](https://github.com/theabhi-labs/Saarthi/actions/runs/49745347788).
- Note: Interactive physical microphone permission dialog & OS hardware denial UX during a live `.\scripts\dev.ps1` GUI run remain pending human interactive verification (verified fail-closed in Electron Main unit tests).

---

## 2. Implemented Privacy & Least-Privilege Voice Controls

1. **Strict Push-to-Talk Activation (No Background Listening):**
   - Zero wake-word engines, zero startup `getUserMedia` calls, zero background audio polling.
   - Microphone capture starts solely via explicit user click on Push-to-Talk or `Ctrl+Shift+M` AND requires explicit opt-in (`PreferencesStore.voiceInputEnabled === true`).

2. **Main-Process Authoritative Microphone Gate (`VoicePermissionManager`):**
   - `session.setPermissionCheckHandler` validates `details.mediaType === 'audio'` (Electron singular property), trusted origin, `isMainFrame`, active WebContents-bound PTT session lease, and live `PreferencesStore.voiceInputEnabled`.
   - `session.setPermissionRequestHandler` validates `details.mediaTypes` (Electron array property) allowing strictly `['audio']` with zero `'video'`/camera permission allowed.
   - Any other permission (`geolocation`, `notifications`, camera, iframes, untrusted origins, expired/missing PTT leases) fails closed (`false`).
   - Leases automatically revoke upon PTT stop, cancellation, error, renderer unload/navigation, or `webContents` `destroyed`.

3. **Zero-Trust Renderer & Strict CSP Preserved:**
   - Audio capture runs inside `src/renderer/public/worklets/saarthi-pcm-processor.js` served strictly from `'self'` rather than `blob:` URLs, leaving `RENDERER_CSP_POLICY` unchanged (`script-src 'self'; object-src 'none'`).
   - Raw `ipcRenderer`, Node APIs, sidecar Bearer tokens, and Gemini API keys never touch Preload or Renderer (`validate_repo.py` passed).

4. **3-Layer Bounded WAV Validation:**
   - **Renderer:** Caps recording at `45s` (`MAX_CAPTURE_DURATION_MS`) and `2 MiB` (`MAX_WAV_PAYLOAD_BYTES`); downsamples to `16 kHz` mono `16-bit` PCM RIFF/WAVE.
   - **Electron Main (`validateVoiceTranscribePayload`):** Validates base64 format, `<= 2 MiB`, `RIFF`/`WAVE`/`fmt `/`data` chunks, PCM format `1`, mono channel `1`, `16,000 Hz`, `16-bit`, `100ms..45000ms` duration, and `<= 500ms` mismatch against encoded byte count.
   - **FastAPI (`decode_and_validate_wav`):** Independently re-verifies all RIFF/PCM header invariants and bounds before touching `STTProvider`.

5. **Zero Local Audio Persistence & Safe Error Hygiene:**
   - Recorded PCM buffers exist solely in transient RAM and are dereferenced immediately on stop/abort/cancel.
   - Disk verification confirmed `0` `.wav` files written inside the workspace during testing and live Electron runs.
   - No audio payloads, transcriptions, Bearer tokens, or Gemini credentials appear in exceptions, HTTP responses, or logs.

6. **Transparent Cloud Audio Disclosure & Editable Confirmation:**
   - UI and privacy documentation clearly disclose that captured Push-to-Talk WAV audio transmits transiently over HTTPS to Google's Gemini API for speech transcription (governed by applicable Gemini API billing/tier terms) while local Text-to-Speech runs offline via Windows OneCore.
   - Recognized speech defaults to an editable confirmation bar (`autoSendVoiceTranscript: false` default) before dispatching to the chat endpoint.
