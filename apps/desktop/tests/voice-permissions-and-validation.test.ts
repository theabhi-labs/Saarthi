import { EventEmitter } from 'node:events';
import type { WebContents } from 'electron';
import { describe, expect, it } from 'vitest';
import { VoicePermissionManager } from '@main/voicePermissions';
import {
  validatePreferencesPatch,
  validateVoiceCaptureIntentPayload,
  validateVoiceSynthesizePayload,
  validateVoiceTranscribePayload,
} from '@main/security';
import { encodeWav16BitPcm, uint8ArrayToBase64 } from '@renderer/voice/audioCapture';

function makeMockWebContents(
  id = 1,
  destroyed = false
): Pick<WebContents, 'id' | 'once' | 'isDestroyed'> & { emitDestroyed: () => void } {
  const emitter = new EventEmitter();
  return {
    id,
    isDestroyed: () => destroyed,
    once: ((event: string, listener: () => void) => {
      emitter.once(event, listener);
    }) as unknown as WebContents['once'],
    emitDestroyed: () => {
      emitter.emit('destroyed');
    },
  };
}

function makeValidWavBase64(durationMs = 500, sampleRate = 16_000): string {
  const sampleCount = Math.round((sampleRate * durationMs) / 1000);
  const samples = new Float32Array(sampleCount);
  const wav = encodeWav16BitPcm(samples, sampleRate);
  return uint8ArrayToBase64(wav);
}

describe('Phase 5 Electron Main Voice Permissions & Payload Validation', () => {
  it('denies microphone by default and requires active Main-owned WebContents-bound PTT lease', () => {
    let now = 1_000_000;
    let voiceEnabled = false;
    const devOrigin = 'http://127.0.0.1:5173';
    const bundledIndex = 'C:\\app\\dist\\renderer\\index.html';

    const mgr = new VoicePermissionManager({
      devOrigin,
      bundledIndexPath: bundledIndex,
      isVoiceInputEnabled: () => voiceEnabled,
      leaseTtlMs: 60_000,
      nowMs: () => now,
    });

    const wc = makeMockWebContents(7);

    // 1. Denied without voiceInputEnabled even if authorized
    expect(mgr.authorizePtt('voice_test_1', wc)).toEqual({
      authorized: false,
      reason: 'Voice input is disabled in Saarthi Settings.',
    });

    voiceEnabled = true;

    // 2. Denied without active PTT lease
    expect(
      mgr.evaluatePermissionCheck({
        webContentsId: 7,
        permission: 'media',
        requestingOrigin: devOrigin,
        isMainFrame: true,
        mediaType: 'audio',
      })
    ).toBe(false);

    // 3. Grant lease -> check (mediaType) and request (mediaTypes) allow strictly trusted audio-only main-frame
    expect(mgr.authorizePtt('voice_test_1', wc)).toEqual({ authorized: true });

    expect(
      mgr.evaluatePermissionCheck({
        webContentsId: 7,
        permission: 'media',
        requestingOrigin: devOrigin,
        isMainFrame: true,
        mediaType: 'audio',
      })
    ).toBe(true);
    expect(
      mgr.evaluatePermissionRequest({
        webContentsId: 7,
        permission: 'media',
        requestingUrl: `${devOrigin}/`,
        isMainFrame: true,
        mediaTypes: ['audio'],
      })
    ).toBe(true);

    // 4. Denies camera/video, mixed media, iframes, wrong origin, wrong WebContents, other permissions
    expect(
      mgr.evaluatePermissionCheck({
        webContentsId: 7,
        permission: 'media',
        requestingOrigin: devOrigin,
        isMainFrame: true,
        mediaType: 'video',
      })
    ).toBe(false);
    expect(
      mgr.evaluatePermissionRequest({
        webContentsId: 7,
        permission: 'media',
        requestingUrl: `${devOrigin}/`,
        isMainFrame: true,
        mediaTypes: ['audio', 'video'],
      })
    ).toBe(false);
    expect(
      mgr.evaluatePermissionRequest({
        webContentsId: 7,
        permission: 'media',
        requestingUrl: `${devOrigin}/`,
        isMainFrame: false,
        mediaTypes: ['audio'],
      })
    ).toBe(false);
    expect(
      mgr.evaluatePermissionCheck({
        webContentsId: 7,
        permission: 'media',
        requestingOrigin: 'https://evil.example',
        isMainFrame: true,
        mediaType: 'audio',
      })
    ).toBe(false);
    expect(
      mgr.evaluatePermissionCheck({
        webContentsId: 99,
        permission: 'media',
        requestingOrigin: devOrigin,
        isMainFrame: true,
        mediaType: 'audio',
      })
    ).toBe(false);
    expect(
      mgr.evaluatePermissionCheck({
        webContentsId: 7,
        permission: 'geolocation',
        requestingOrigin: devOrigin,
        isMainFrame: true,
        mediaType: 'audio',
      })
    ).toBe(false);

    // 5. Expiry revokes permission
    now += 61_000;
    expect(
      mgr.evaluatePermissionCheck({
        webContentsId: 7,
        permission: 'media',
        requestingOrigin: devOrigin,
        isMainFrame: true,
        mediaType: 'audio',
      })
    ).toBe(false);

    // 6. Destroyed WebContents revokes lease automatically
    expect(mgr.authorizePtt('voice_test_2', wc)).toEqual({ authorized: true });
    wc.emitDestroyed();
    expect(
      mgr.evaluatePermissionRequest({
        webContentsId: 7,
        permission: 'media',
        requestingUrl: `${devOrigin}/`,
        isMainFrame: true,
        mediaTypes: ['audio'],
      })
    ).toBe(false);
  });

  it('validates voice capture intent and voice preference updates strictly', () => {
    expect(validateVoiceCaptureIntentPayload({ sessionId: 'voice_1234', active: true })).toEqual({
      sessionId: 'voice_1234',
      active: true,
    });
    expect(() =>
      validateVoiceCaptureIntentPayload({ sessionId: 'bad id!', active: true })
    ).toThrow();

    expect(
      validatePreferencesPatch({
        voiceInputEnabled: true,
        voiceOutputEnabled: true,
        voiceLanguage: 'hi',
        voiceSpeed: 1.2,
        voiceId: 'Microsoft Ravi',
        autoSendVoiceTranscript: false,
      })
    ).toEqual({
      voiceInputEnabled: true,
      voiceOutputEnabled: true,
      voiceLanguage: 'hi',
      voiceSpeed: 1.2,
      voiceId: 'Microsoft Ravi',
      autoSendVoiceTranscript: false,
    });

    expect(() => validatePreferencesPatch({ voiceLanguage: 'fr' })).toThrow();
    expect(() => validatePreferencesPatch({ voiceSpeed: 3.5 })).toThrow();
  });

  it('enforces 16 kHz mono 16-bit PCM WAV header, size, and duration consistency in Electron Main', () => {
    const validAudio = makeValidWavBase64(500, 16_000);
    expect(
      validateVoiceTranscribePayload({
        sessionId: 'voice_abc123',
        audioBase64: validAudio,
        mimeType: 'audio/wav',
        durationMs: 500,
        language: 'auto',
      }).durationMs
    ).toBe(500);

    // Reject duration metadata mismatch (> 500ms tolerance)
    expect(() =>
      validateVoiceTranscribePayload({
        sessionId: 'voice_abc123',
        audioBase64: validAudio,
        mimeType: 'audio/wav',
        durationMs: 4000,
        language: 'auto',
      })
    ).toThrow(/duration metadata/i);

    // Reject wrong sample rate (48 kHz instead of 16 kHz)
    const wrongRate = makeValidWavBase64(500, 48_000);
    expect(() =>
      validateVoiceTranscribePayload({
        sessionId: 'voice_abc123',
        audioBase64: wrongRate,
        mimeType: 'audio/wav',
        durationMs: 500,
        language: 'en',
      })
    ).toThrow(/16000 Hz/i);

    // Reject non-WAV header
    const badHeader = Buffer.from('NOT_A_WAV_HEADER'.repeat(8)).toString('base64');
    expect(() =>
      validateVoiceTranscribePayload({
        sessionId: 'voice_abc123',
        audioBase64: badHeader,
        mimeType: 'audio/wav',
        durationMs: 500,
        language: 'hi',
      })
    ).toThrow(/RIFF\/WAVE/i);

    // Reject > 45s duration bound
    expect(() =>
      validateVoiceTranscribePayload({
        sessionId: 'voice_abc123',
        audioBase64: validAudio,
        mimeType: 'audio/wav',
        durationMs: 46_000,
        language: 'auto',
      })
    ).toThrow(/45000ms/i);
  });

  it('validates TTS synthesize payloads and rejects oversized or invalid speed requests', () => {
    expect(
      validateVoiceSynthesizePayload({
        sessionId: 'voice_tts_1',
        text: 'Namaste Saarthi',
        languageHint: 'hi',
        speed: 1.0,
      }).text
    ).toBe('Namaste Saarthi');

    expect(() =>
      validateVoiceSynthesizePayload({
        sessionId: 'voice_tts_1',
        text: 'a'.repeat(301),
        languageHint: 'en',
        speed: 1.0,
      })
    ).toThrow(/300 characters/i);

    expect(() =>
      validateVoiceSynthesizePayload({
        sessionId: 'voice_tts_1',
        text: 'Hello',
        languageHint: 'en',
        speed: 0.2,
      })
    ).toThrow(/speed/i);
  });
});
