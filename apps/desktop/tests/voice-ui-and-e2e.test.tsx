import fs from 'node:fs';
import path from 'node:path';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SidecarSupervisor } from '@main/sidecar';
import { MainVoiceBridge } from '@main/voiceBridge';
import { App } from '@renderer/App';
import { BackendSaarthiChatService } from '@renderer/services/chatService';
import { useAppStore } from '@renderer/stores/useAppStore';
import { setChatServiceForTesting, useChatStore } from '@renderer/stores/useChatStore';
import { setVoiceDependenciesForTesting, useVoiceStore } from '@renderer/stores/useVoiceStore';
import { encodeWav16BitPcm, uint8ArrayToBase64 } from '@renderer/voice/audioCapture';
import type { PttAudioRecorder } from '@renderer/voice/audioCapture';
import type { VoiceAudioPlayer } from '@renderer/voice/audioPlayback';
import {
  DEFAULT_UI_PREFERENCES,
  type ChatStreamEvent,
  type SaarthiDesktopApi,
  type VoiceSynthesizePayload,
} from '@shared/contracts';

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  setVoiceDependenciesForTesting({ recorder: null, player: null });
  delete (window as unknown as { saarthiDesktop?: SaarthiDesktopApi }).saarthiDesktop;
});

function installMockVoiceDesktopBridge(options?: {
  voiceInputEnabled?: boolean;
  voiceOutputEnabled?: boolean;
  transcribeFn?: (sessionId: string) => Promise<{ transcript: string; languageDetected: string }>;
  synthesizeSpy?: (payload: VoiceSynthesizePayload) => void;
  cancelSpy?: (sessionId: string) => void;
}) {
  const listeners = new Set<(event: ChatStreamEvent) => void>();
  let prefs = {
    ...DEFAULT_UI_PREFERENCES,
    onboardingCompleted: true,
    voiceInputEnabled: options?.voiceInputEnabled ?? true,
    voiceOutputEnabled: options?.voiceOutputEnabled ?? true,
  };

  const emitChat = (event: ChatStreamEvent): void => {
    for (const cb of listeners) {
      cb(event);
    }
  };

  const wavSample = uint8ArrayToBase64(encodeWav16BitPcm(new Float32Array(3200), 16_000));

  const stub: SaarthiDesktopApi = {
    phase: 'phase-5-voice-intelligence',
    app: {
      getInfo: () =>
        Promise.resolve({
          appName: 'Saarthi',
          appVersion: '0.2.0-phase5',
          platform: 'win32',
          totalRamGb: 8,
          systemReducedMotion: false,
        }),
    },
    ai: {
      getStatus: () =>
        Promise.resolve({
          provider: 'gemini',
          configured: true,
          ready: true,
          defaultModel: 'gemini-3.5-flash-lite',
          status: 'ready',
          message: 'Gemini API ready.',
        }),
    },
    chat: {
      startStream: (payload) => {
        setTimeout(() => {
          emitChat({
            type: 'delta',
            requestId: payload.requestId,
            delta: 'Namaste! I received your voice message.',
          });
          emitChat({
            type: 'complete',
            requestId: payload.requestId,
            provider: 'gemini',
            model: 'gemini-3.5-flash-lite',
            finishReason: 'stop',
            usage: null,
          });
        }, 10);
        return Promise.resolve({ accepted: true, requestId: payload.requestId });
      },
      cancelStream: (requestId) => Promise.resolve({ cancelled: true, requestId }),
      onStreamEvent: (listener) => {
        listeners.add(listener);
        return () => {
          listeners.delete(listener);
        };
      },
    },
    preferences: {
      get: () => Promise.resolve({ ...prefs }),
      update: (patch) => {
        prefs = { ...prefs, ...patch };
        return Promise.resolve({ ...prefs });
      },
    },
    onboarding: {
      complete: () => {
        prefs = { ...prefs, onboardingCompleted: true };
        return Promise.resolve({ ...prefs });
      },
      reset: () => {
        prefs = { ...prefs, onboardingCompleted: false };
        return Promise.resolve({ ...prefs });
      },
    },
    system: {
      checkBackendHealth: () =>
        Promise.resolve({
          reachable: true,
          status: 'healthy',
          checkedAt: '2026-12-16T12:00:00.000Z',
          message: 'Healthy',
        }),
      getSidecarStatus: () =>
        Promise.resolve({
          state: 'ready',
          restartCount: 0,
          lastError: null,
          startedAt: '2026-12-16T12:00:00.000Z',
          updatedAt: '2026-12-16T12:00:00.000Z',
        }),
      restartSidecar: () =>
        Promise.resolve({
          state: 'ready',
          restartCount: 1,
          lastError: null,
          startedAt: '2026-12-16T12:00:00.000Z',
          updatedAt: '2026-12-16T12:00:00.000Z',
        }),
      onSidecarStatus: () => () => {},
    },
    voice: {
      setCaptureIntent: (payload) =>
        Promise.resolve({
          authorized: prefs.voiceInputEnabled,
          sessionId: payload.sessionId,
          ...(prefs.voiceInputEnabled
            ? {}
            : { reason: 'Voice input is disabled in Saarthi Settings.' }),
        }),
      getVoices: () =>
        Promise.resolve({
          provider: 'windows_onecore',
          voices: [
            {
              id: 'voice-ravi',
              name: 'Microsoft Ravi',
              language: 'en-IN',
              gender: 'male',
              isDefault: true,
            },
          ],
          hindiAvailable: false,
          fallbackNotice: 'No Windows hi-IN voice installed; using en-IN fallback.',
        }),
      transcribe: async (payload) => {
        const res = options?.transcribeFn
          ? await options.transcribeFn(payload.sessionId)
          : { transcript: 'Mausam kaisa hai', languageDetected: 'hi' };
        return {
          sessionId: payload.sessionId,
          transcript: res.transcript,
          languageDetected: res.languageDetected,
          provider: 'mock_stt',
          model: 'mock-stt',
          durationMs: payload.durationMs,
        };
      },
      synthesize: (payload) => {
        options?.synthesizeSpy?.(payload);
        return Promise.resolve({
          sessionId: payload.sessionId,
          audioBase64: wavSample,
          mimeType: 'audio/wav',
          voiceId: payload.voiceId ?? 'voice-ravi',
          voiceName: 'Microsoft Ravi',
          voiceLanguage: 'en-IN',
          provider: 'windows_onecore',
          fallbackUsed: true,
          fallbackReason: 'Fallback to en-IN active.',
        });
      },
      cancel: (sessionId) => {
        options?.cancelSpy?.(sessionId);
        return Promise.resolve({ sessionId, cancelled: true });
      },
    },
    memory: {
      create: () => Promise.reject(new Error('Stubbed out')),
      get: () => Promise.reject(new Error('Stubbed out')),
      list: () => Promise.resolve({ items: [], page: 1, pageSize: 20, total: 0, totalPages: 0 }),
      update: () => Promise.reject(new Error('Stubbed out')),
      delete: () => Promise.reject(new Error('Stubbed out')),
      search: () => Promise.resolve({ query: '', items: [], totalReturned: 0 }),
      listProposals: () => Promise.resolve({ items: [], total: 0 }),
      approveProposal: () => Promise.reject(new Error('Stubbed out')),
      dismissProposal: () => Promise.reject(new Error('Stubbed out')),
    },
    windowControls: {
      minimize: () => Promise.resolve(),
      toggleMaximize: () => Promise.resolve(),
      close: () => Promise.resolve(),
    },
  };

  (window as unknown as { saarthiDesktop?: SaarthiDesktopApi }).saarthiDesktop = stub;
}

describe('Phase 5 Voice UI End-to-End Lifecycle & Barge-In (Mock Hardware)', () => {
  beforeEach(() => {
    setChatServiceForTesting(new BackendSaarthiChatService());
    useChatStore.setState({ messages: [], isThinking: false, isStreaming: false, error: null });
    useAppStore.setState({
      initialized: false,
      isHydrating: false,
      activeSection: 'assistant',
      activeSettingsTab: 'general',
      preferences: { ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true },
      onboardingOpen: false,
    });
    useVoiceStore.getState().resetToIdle();
  });

  it('completes PTT -> editable transcript confirmation -> streamed reply -> TTS -> Escape/Stop Speaking interruption', async () => {
    const synthesizedTexts: string[] = [];
    const cancelledSessions: string[] = [];
    const wavBytes = encodeWav16BitPcm(new Float32Array(3200), 16_000);
    const fakeRecorder = {
      start: vi.fn(() => Promise.resolve()),
      stop: vi.fn(() => ({
        wavBytes,
        audioBase64: uint8ArrayToBase64(wavBytes),
        durationMs: 200,
      })),
      abort: vi.fn(),
      isRecording: vi.fn(() => true),
    } as unknown as PttAudioRecorder;

    let finishPlayback!: (completed: boolean) => void;
    let gen = 0;
    const fakePlayer = {
      bumpGeneration: () => {
        gen += 1;
        return gen;
      },
      getGeneration: () => gen,
      playWavBase64: vi.fn(
        () =>
          new Promise<boolean>((resolve) => {
            finishPlayback = resolve;
          })
      ),
      stop: vi.fn(() => {
        gen += 1;
        finishPlayback(false);
      }),
    } as unknown as VoiceAudioPlayer;

    setVoiceDependenciesForTesting({ recorder: fakeRecorder, player: fakePlayer });
    installMockVoiceDesktopBridge({
      voiceInputEnabled: true,
      voiceOutputEnabled: true,
      synthesizeSpy: (p) => synthesizedTexts.push(p.text),
      cancelSpy: (sid) => cancelledSessions.push(sid),
    });

    render(<App />);

    // Wait for hydration
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Start Push-to-Talk recording' })).toBeTruthy();
    });

    // 1. Start Push-to-Talk -> Listening
    fireEvent.click(screen.getByRole('button', { name: 'Start Push-to-Talk recording' }));
    await waitFor(() => {
      expect(useVoiceStore.getState().sessionState).toBe('LISTENING');
    });

    // 2. Stop & Transcribe -> AWAITING_CONFIRMATION (editable review bar)
    fireEvent.click(screen.getByRole('button', { name: 'Stop recording and transcribe' }));
    await waitFor(() => {
      expect(useVoiceStore.getState().sessionState).toBe('AWAITING_CONFIRMATION');
    });

    const editBox = screen.getByLabelText<HTMLTextAreaElement>('Edit recognized voice transcript');
    expect(editBox.value).toBe('Mausam kaisa hai');
    fireEvent.change(editBox, { target: { value: 'Aaj ka mausam kaisa hai?' } });

    // 3. Confirm & Send -> sends edited message & begins speaking response
    fireEvent.click(screen.getByRole('button', { name: /Confirm & Send/i }));
    await waitFor(() => {
      expect(synthesizedTexts.length).toBeGreaterThanOrEqual(1);
    });
    expect(synthesizedTexts[0]).toContain('Namaste!');
    expect(screen.getByText('Aaj ka mausam kaisa hai?')).toBeTruthy();

    // 4. Barge-in Stop Speaking halts playback & cancels backend voice work immediately
    await waitFor(() => {
      expect(useVoiceStore.getState().sessionState).toBe('SPEAKING');
    });
    const stopButtons = screen.getAllByRole('button', { name: /Stop Speaking/i });
    expect(stopButtons.length).toBeGreaterThanOrEqual(1);
    if (stopButtons[0]) {
      fireEvent.click(stopButtons[0]);
    }

    await waitFor(() => {
      expect(useVoiceStore.getState().sessionState).toBe('INTERRUPTED');
    });
    expect(cancelledSessions.length).toBeGreaterThanOrEqual(1);
  });

  it('prevents stale STT responses from appearing if cancelled mid-transcription', async () => {
    let resolveStt!: (val: { transcript: string; languageDetected: string }) => void;
    const wavBytes = encodeWav16BitPcm(new Float32Array(3200), 16_000);
    const fakeRecorder = {
      start: vi.fn(() => Promise.resolve()),
      stop: vi.fn(() => ({
        wavBytes,
        audioBase64: uint8ArrayToBase64(wavBytes),
        durationMs: 200,
      })),
      abort: vi.fn(),
    } as unknown as PttAudioRecorder;

    setVoiceDependenciesForTesting({ recorder: fakeRecorder });
    installMockVoiceDesktopBridge({
      transcribeFn: () =>
        new Promise((resolve) => {
          resolveStt = resolve;
        }),
    });

    render(<App />);
    await waitFor(() => {
      expect(useAppStore.getState().initialized).toBe(true);
    });

    await useVoiceStore.getState().startPushToTalk();
    const stopPromise = useVoiceStore.getState().stopPushToTalk();
    await waitFor(() => {
      expect(useVoiceStore.getState().sessionState).toBe('TRANSCRIBING');
    });

    // User cancels mid-transcription
    await useVoiceStore.getState().cancelVoice();
    expect(useVoiceStore.getState().sessionState).toBe('INTERRUPTED');

    // Late STT arrival from cancelled session MUST be ignored cleanly
    resolveStt({ transcript: 'Stale late audio text', languageDetected: 'en' });
    await stopPromise;
    expect(useVoiceStore.getState().pendingTranscript).toBeNull();
    expect(useVoiceStore.getState().sessionState).toBe('INTERRUPTED');
  });

  it('displays voice settings, installed OneCore fallback notice, and disables PTT cleanly when mic is off', async () => {
    installMockVoiceDesktopBridge({ voiceInputEnabled: false, voiceOutputEnabled: true });
    render(<App />);

    await waitFor(() => {
      expect(useAppStore.getState().initialized).toBe(true);
    });

    fireEvent.click(screen.getByRole('button', { name: /^Settings$/i }));
    fireEvent.click(screen.getByRole('button', { name: /^Voice$/i }));

    await waitFor(() => {
      expect(screen.getByText(/Microsoft Ravi \(en-IN\)/i)).toBeTruthy();
      expect(screen.getByText(/No Windows hi-IN voice installed/i)).toBeTruthy();
    });
  });
});

const BACKEND_DIR = path.resolve(__dirname, '../../backend');
const PYTHON_EXE = path.join(BACKEND_DIR, '.venv', 'Scripts', 'python.exe');
const shouldSkipWithoutVenv = !fs.existsSync(PYTHON_EXE) && !process.env['CI'];

describe.skipIf(shouldSkipWithoutVenv)(
  'Phase 5 Controlled Backend Integration: MainVoiceBridge -> Real FastAPI Sidecar (WindowsOneCore + MockSTT)',
  () => {
    let supervisor: SidecarSupervisor;
    let voiceBridge: MainVoiceBridge;
    const prevStt = process.env['SAARTHI_VOICE_STT_PROVIDER'];

    beforeAll(async () => {
      process.env['SAARTHI_VOICE_STT_PROVIDER'] = 'mock';
      supervisor = new SidecarSupervisor({
        backendDir: BACKEND_DIR,
        pythonExecutable: PYTHON_EXE,
        startupTimeoutMs: 12_000,
        gracefulShutdownTimeoutMs: 3_500,
        beforeStop: () => {
          voiceBridge.cancelAll();
        },
      });
      await supervisor.start();
      voiceBridge = new MainVoiceBridge(() => supervisor.getConnectionConfig());
    }, 20_000);

    afterAll(async () => {
      await supervisor.stop();
      if (prevStt === undefined) {
        delete process.env['SAARTHI_VOICE_STT_PROVIDER'];
      } else {
        process.env['SAARTHI_VOICE_STT_PROVIDER'] = prevStt;
      }
    });

    it('enumerates real Windows OneCore voices, transcribes valid WAV via FastAPI, and synthesizes real speech WAV', async () => {
      const catalog = await voiceBridge.getVoices();
      expect(catalog.provider).toBe('windows-oncore');
      expect(catalog.voices.length).toBeGreaterThan(0);

      const wavBytes = encodeWav16BitPcm(new Float32Array(3200), 16_000);
      const stt = await voiceBridge.transcribe({
        sessionId: 'voice_e2e_stt_1',
        audioBase64: uint8ArrayToBase64(wavBytes),
        mimeType: 'audio/wav',
        durationMs: 200,
        language: 'auto',
      });
      expect(stt.provider).toBe('mock-stt');
      expect(stt.transcript.length).toBeGreaterThan(0);

      const tts = await voiceBridge.synthesize({
        sessionId: 'voice_e2e_tts_1',
        text: 'Namaste from Saarthi Windows OneCore test.',
        languageHint: 'hi',
        speed: 1.0,
      });
      expect(tts.provider).toBe('windows-oncore');
      const decoded = Buffer.from(tts.audioBase64, 'base64');
      expect(decoded.subarray(0, 4).toString('ascii')).toBe('RIFF');
      expect(decoded.length).toBeGreaterThan(1000);
    }, 15_000);
  }
);
