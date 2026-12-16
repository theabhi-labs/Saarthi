import { describe, expect, it, vi } from 'vitest';
import { MainVoiceBridge } from '@main/voiceBridge';
import {
  downsampleTo16kHzMono,
  encodeWav16BitPcm,
  PttAudioRecorder,
} from '@renderer/voice/audioCapture';
import { VoiceAudioPlayer } from '@renderer/voice/audioPlayback';
import { extractCompletedSpeechChunks, sanitizeSpeechText } from '@renderer/voice/speechSanitizer';
import {
  assertVoiceTransition,
  canTransitionVoiceState,
  VALID_VOICE_TRANSITIONS,
} from '@renderer/voice/voiceStateMachine';
import type { VoiceSessionState } from '@shared/contracts';

describe('Phase 5 Voice State Machine, Resampling, Sanitizer, and Cancellation', () => {
  it('enforces explicit allowed and forbidden voice state transitions across all 10 states', () => {
    const allStates = Object.keys(VALID_VOICE_TRANSITIONS) as VoiceSessionState[];
    expect(allStates).toHaveLength(10);

    // Self-transitions must always be disallowed
    for (const s of allStates) {
      expect(canTransitionVoiceState(s, s)).toBe(false);
    }

    expect(assertVoiceTransition('IDLE', 'REQUESTING_PERMISSION')).toBe('REQUESTING_PERMISSION');
    expect(assertVoiceTransition('REQUESTING_PERMISSION', 'LISTENING')).toBe('LISTENING');
    expect(assertVoiceTransition('LISTENING', 'STOPPING_RECORDING')).toBe('STOPPING_RECORDING');
    expect(assertVoiceTransition('STOPPING_RECORDING', 'TRANSCRIBING')).toBe('TRANSCRIBING');
    expect(assertVoiceTransition('TRANSCRIBING', 'AWAITING_CONFIRMATION')).toBe(
      'AWAITING_CONFIRMATION'
    );
    expect(assertVoiceTransition('AWAITING_CONFIRMATION', 'PROCESSING')).toBe('PROCESSING');
    expect(assertVoiceTransition('PROCESSING', 'SPEAKING')).toBe('SPEAKING');
    expect(assertVoiceTransition('SPEAKING', 'INTERRUPTED')).toBe('INTERRUPTED');
    expect(assertVoiceTransition('INTERRUPTED', 'IDLE')).toBe('IDLE');

    // Invalid jump: cannot go directly from IDLE to AWAITING_CONFIRMATION or LISTENING
    expect(() => assertVoiceTransition('IDLE', 'LISTENING')).toThrow(/Invalid voice state/);
    expect(() => assertVoiceTransition('IDLE', 'AWAITING_CONFIRMATION')).toThrow();
    expect(() => assertVoiceTransition('TRANSCRIBING', 'LISTENING')).toThrow();
  });

  it('downsamples 48 kHz PCM cleanly to 16 kHz mono and encodes canonical 16-bit PCM WAV', () => {
    const sourceSamples = new Float32Array(48_000); // 1 second @ 48 kHz
    for (let i = 0; i < sourceSamples.length; i += 1) {
      sourceSamples[i] = Math.sin((2 * Math.PI * 440 * i) / 48_000);
    }

    const downsampled = downsampleTo16kHzMono(sourceSamples, 48_000);
    expect(downsampled.length).toBe(16_000);

    const wav = encodeWav16BitPcm(downsampled, 16_000);
    expect(wav.length).toBe(44 + 16_000 * 2);
    expect(Buffer.from(wav.subarray(0, 4)).toString('ascii')).toBe('RIFF');
    expect(Buffer.from(wav.subarray(8, 12)).toString('ascii')).toBe('WAVE');
  });

  it('sanitizes markdown/code/URLs out of spoken text and extracts bounded streaming chunks', () => {
    const raw =
      'Here is **your answer**. Check [docs](https://ai.google.dev/gemini-api) for info.\n```ts\nconst x = 1;\n```\nBolo, samajh aaya?';
    const cleaned = sanitizeSpeechText(raw);
    expect(cleaned).not.toContain('**');
    expect(cleaned).not.toContain('https://');
    expect(cleaned).not.toContain('const x');
    expect(cleaned).toContain('your answer');
    expect(cleaned).toContain('Bolo, samajh aaya?');

    // Partial fence stays buffered until completed
    const partial = extractCompletedSpeechChunks('First sentence. ```ts\nconst a = 1;', false, 300);
    expect(partial.chunks).toEqual(['First sentence.']);
    expect(partial.remainder).toContain('```ts');

    const flushed = extractCompletedSpeechChunks('Hello world! How are you?', true, 300);
    expect(flushed.chunks).toEqual(['Hello world!', 'How are you?']);
  });

  it('releases microphone hardware tracks cleanly and surfaces permission/device errors', async () => {
    const trackStop = vi.fn();
    const deniedRecorder = new PttAudioRecorder({
      getUserMedia: () => Promise.reject(new DOMException('Denied', 'NotAllowedError')),
    });
    await expect(deniedRecorder.start()).rejects.toMatchObject({ name: 'permission_denied' });

    const unavailableRecorder = new PttAudioRecorder({
      getUserMedia: () => Promise.reject(new DOMException('No mic', 'NotFoundError')),
    });
    await expect(unavailableRecorder.start()).rejects.toMatchObject({ name: 'device_unavailable' });

    const closeCtx = vi.fn(() => Promise.resolve());
    const workletDisconnect = vi.fn();
    const fakeStream = {
      getTracks: () => [{ stop: trackStop }],
    } as unknown as MediaStream;

    const workletRef: {
      handler: ((evt: MessageEvent<Float32Array>) => void) | null;
    } = { handler: null };
    const origWorkletNode = globalThis.AudioWorkletNode;
    try {
      class FakeWorkletNode {
        public port = {
          set onmessage(fn: ((evt: MessageEvent<Float32Array>) => void) | null) {
            workletRef.handler = fn;
          },
        };
        public disconnect = workletDisconnect;
      }
      (globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = FakeWorkletNode;

      const fakeCtx = {
        state: 'running',
        sampleRate: 16_000,
        audioWorklet: {
          addModule: () => Promise.resolve(),
        },
        createMediaStreamSource: () => ({
          connect: vi.fn(),
          disconnect: vi.fn(),
        }),
        close: closeCtx,
      } as unknown as AudioContext;

      const recorder = new PttAudioRecorder({
        getUserMedia: () => Promise.resolve(fakeStream),
        createAudioContext: () => fakeCtx,
      });

      await recorder.start();
      expect(recorder.isRecording()).toBe(true);

      // Push 3200 samples (200 ms @ 16 kHz)
      workletRef.handler?.({
        data: new Float32Array(3200).fill(0.1),
      } as MessageEvent<Float32Array>);

      const audio = recorder.stop();
      expect(audio.durationMs).toBe(200);
      expect(trackStop).toHaveBeenCalledTimes(1);
      expect(workletDisconnect).toHaveBeenCalledTimes(1);
      expect(closeCtx).toHaveBeenCalledTimes(1);

      // Calling abort on second start also releases hardware cleanly
      await recorder.start();
      recorder.abort();
      expect(recorder.isRecording()).toBe(false);
      expect(trackStop).toHaveBeenCalledTimes(2);
    } finally {
      (globalThis as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = origWorkletNode;
    }
  });

  it('halts VoiceAudioPlayer immediately on stop() and ignores stale playback generations', async () => {
    const sourceStop = vi.fn();
    const endedRef: { cb: (() => void) | null } = { cb: null };
    const fakeCtx = {
      state: 'running',
      destination: {},
      decodeAudioData: () => Promise.resolve({} as AudioBuffer),
      createBufferSource: () => ({
        buffer: null,
        connect: vi.fn(),
        disconnect: vi.fn(),
        start: vi.fn(),
        stop: sourceStop,
        set onended(fn: (() => void) | null) {
          endedRef.cb = fn;
        },
      }),
      close: () => Promise.resolve(),
    } as unknown as AudioContext;

    const player = new VoiceAudioPlayer({ createAudioContext: () => fakeCtx });
    const gen1 = player.bumpGeneration();

    const playPromise = player.playWavBase64('UklGRiQAAABXQVZF', gen1);
    await new Promise((r) => setTimeout(r, 15));
    expect(player.isPlaying()).toBe(true);

    player.stop();
    expect(sourceStop).toHaveBeenCalledTimes(1);
    const finishedNormally = await playPromise;
    expect(finishedNormally).toBe(false);
    expect(player.isPlaying()).toBe(false);

    // Late stale callback or stale generation must not play
    endedRef.cb?.();
    const stalePlay = await player.playWavBase64('UklGRiQAAABXQVZF', gen1);
    expect(stalePlay).toBe(false);
  });

  it('MainVoiceBridge gracefully reports unavailable sidecar without throwing', async () => {
    const bridge = new MainVoiceBridge(() => null);
    const catalog = await bridge.getVoices();
    expect(catalog.provider).toBe('unavailable');
    expect(catalog.voices).toEqual([]);
    await expect(bridge.cancelSession('voice_missing')).resolves.toEqual({
      sessionId: 'voice_missing',
      cancelled: false,
    });
  });
});
