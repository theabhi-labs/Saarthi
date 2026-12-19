import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App } from '@renderer/App';
import { BackendSaarthiChatService } from '@renderer/services/chatService';
import { useAppStore } from '@renderer/stores/useAppStore';
import { setChatServiceForTesting, useChatStore } from '@renderer/stores/useChatStore';
import {
  DEFAULT_UI_PREFERENCES,
  type ChatStreamEvent,
  type SaarthiDesktopApi,
} from '@shared/contracts';

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

function installMockedPreload(
  overrides?: Partial<{
    onStartStream: (
      requestId: string,
      emit: (event: ChatStreamEvent) => void
    ) => void | Promise<void>;
    onCancelStream: (requestId: string) => void;
  }>
): { cancelSpy: ReturnType<typeof vi.fn> } {
  const listeners = new Set<(event: ChatStreamEvent) => void>();
  const cancelSpy = vi.fn((requestId: string) => {
    overrides?.onCancelStream?.(requestId);
    return Promise.resolve({ cancelled: true, requestId });
  });

  const emit = (evt: ChatStreamEvent): void => {
    for (const cb of listeners) {
      cb(evt);
    }
  };

  const stub: SaarthiDesktopApi = {
    phase: 'phase-4-ai-brain',
    app: {
      getInfo: () =>
        Promise.resolve({
          appName: 'Saarthi',
          appVersion: '0.2.0-phase4',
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
          defaultModel: 'gemini-3.8-flash',
          status: 'ready',
          message: 'Gemini API key is configured.',
        }),
    },
    chat: {
      startStream: (payload) => {
        if (overrides?.onStartStream) {
          void overrides.onStartStream(payload.requestId, emit);
        }
        return Promise.resolve({ accepted: true, requestId: payload.requestId });
      },
      cancelStream: cancelSpy,
      onStreamEvent: (listener) => {
        listeners.add(listener);
        return () => {
          listeners.delete(listener);
        };
      },
    },
    preferences: {
      get: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true }),
      update: (patch) =>
        Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true, ...patch }),
    },
    onboarding: {
      complete: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true }),
      reset: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: false }),
    },
    system: {
      checkBackendHealth: () =>
        Promise.resolve({
          reachable: true,
          status: 'healthy',
          version: '0.2.0-phase4',
          checkedAt: '2026-12-16T11:00:00.000Z',
          message: 'Local Python FastAPI sidecar is reachable.',
        }),
      getSidecarStatus: () =>
        Promise.resolve({
          state: 'ready',
          restartCount: 0,
          lastError: null,
          startedAt: '2026-12-16T11:00:00.000Z',
          updatedAt: '2026-12-16T11:00:00.000Z',
        }),
      restartSidecar: () =>
        Promise.resolve({
          state: 'ready',
          restartCount: 1,
          lastError: null,
          startedAt: '2026-12-16T11:01:00.000Z',
          updatedAt: '2026-12-16T11:01:00.000Z',
        }),
      onSidecarStatus: () => () => {},
    },
    voice: {
      setCaptureIntent: (payload) =>
        Promise.resolve({ authorized: true, sessionId: payload.sessionId }),
      getVoices: () =>
        Promise.resolve({
          provider: 'mock_tts',
          voices: [],
          hindiAvailable: false,
          fallbackNotice: null,
        }),
      transcribe: (payload) =>
        Promise.resolve({
          sessionId: payload.sessionId,
          transcript: 'mock',
          languageDetected: 'en',
          provider: 'mock_stt',
          model: 'mock',
          durationMs: payload.durationMs,
        }),
      synthesize: (payload) =>
        Promise.resolve({
          sessionId: payload.sessionId,
          audioBase64: '',
          mimeType: 'audio/wav',
          voiceId: payload.voiceId ?? 'mock',
          voiceName: 'Mock Voice',
          voiceLanguage: 'en-US',
          provider: 'mock_tts',
          fallbackUsed: false,
          fallbackReason: null,
        }),
      cancel: (sessionId) => Promise.resolve({ sessionId, cancelled: true }),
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
  return { cancelSpy };
}

describe('Phase 4 Saarthi Streaming UI & Error Resilience', () => {
  beforeEach(() => {
    useChatStore.setState({ messages: [], isThinking: false, isStreaming: false, error: null });
    useAppStore.setState({
      initialized: true,
      isHydrating: false,
      activeSection: 'assistant',
      activeSettingsTab: 'general',
      preferences: { ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true },
      appInfo: {
        appName: 'Saarthi',
        appVersion: '0.2.0-phase4',
        platform: 'win32',
        totalRamGb: 8,
        systemReducedMotion: false,
      },
      backendHealth: {
        reachable: true,
        status: 'healthy',
        version: '0.2.0-phase4',
        checkedAt: '2026-12-16T11:00:00.000Z',
        message: 'Healthy',
      },
      sidecarStatus: {
        state: 'ready',
        restartCount: 0,
        lastError: null,
        startedAt: '2026-12-16T11:00:00.000Z',
        updatedAt: '2026-12-16T11:00:00.000Z',
      },
      aiStatus: {
        provider: 'gemini',
        configured: true,
        ready: true,
        defaultModel: 'gemini-3.8-flash',
        status: 'ready',
        message: 'Gemini configured',
      },
      isCheckingBackend: false,
      isRestartingSidecar: false,
      onboardingOpen: false,
      voiceVisualState: 'idle',
    });
  });

  afterEach(() => {
    setChatServiceForTesting(null);
    delete (window as unknown as { saarthiDesktop?: SaarthiDesktopApi }).saarthiDesktop;
  });

  it('streams incremental deltas into chat message bubble and shows model badge on completion', async () => {
    installMockedPreload({
      onStartStream: (requestId, emit) => {
        setTimeout(() => {
          emit({ type: 'delta', requestId, delta: 'Namaste ' });
        }, 10);
        setTimeout(() => {
          emit({ type: 'delta', requestId, delta: 'dost!' });
        }, 25);
        setTimeout(() => {
          emit({
            type: 'complete',
            requestId,
            provider: 'gemini',
            model: 'gemini-3.8-flash',
            finishReason: 'STOP',
            usage: { inputTokens: 12, outputTokens: 8, totalTokens: 20 },
          });
        }, 40);
      },
    });
    setChatServiceForTesting(new BackendSaarthiChatService());

    render(<App />);
    const textarea = screen.getByLabelText('Message Saarthi');
    fireEvent.change(textarea, { target: { value: 'Hello Saarthi' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    expect(screen.getByText(/Saarthi is thinking/i)).toBeTruthy();

    await waitFor(() => {
      expect(screen.getByText('Namaste dost!')).toBeTruthy();
      expect(screen.getByText('gemini-3.8-flash')).toBeTruthy();
    });
  });

  it('preserves partial streamed content when mid-stream error occurs and supports retry', async () => {
    let attempt = 0;
    installMockedPreload({
      onStartStream: (requestId, emit) => {
        attempt += 1;
        if (attempt === 1) {
          setTimeout(() => {
            emit({ type: 'delta', requestId, delta: 'Partial answer...' });
          }, 10);
          setTimeout(() => {
            emit({
              type: 'error',
              requestId,
              code: 'network_interrupted',
              message: 'Connection dropped mid-stream.',
              retryable: true,
            });
          }, 25);
        } else {
          setTimeout(() => {
            emit({ type: 'delta', requestId, delta: 'Recovered full reply.' });
          }, 10);
          setTimeout(() => {
            emit({
              type: 'complete',
              requestId,
              provider: 'gemini',
              model: 'gemini-3.8-flash',
              finishReason: 'STOP',
              usage: null,
            });
          }, 25);
        }
      },
    });
    setChatServiceForTesting(new BackendSaarthiChatService());

    render(<App />);
    const textarea = screen.getByLabelText('Message Saarthi');
    fireEvent.change(textarea, { target: { value: 'Explain closures' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    await waitFor(() => {
      expect(screen.getByText('Partial answer...')).toBeTruthy();
      expect(screen.getByText('Partial')).toBeTruthy();
      expect(screen.getByText(/Connection dropped mid-stream/i)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));
    await waitFor(() => {
      expect(screen.getByText('Recovered full reply.')).toBeTruthy();
    });
  });

  it('supports user cancellation via Stop button and blocks duplicate submission while streaming', async () => {
    const startSpy = vi.fn();
    const { cancelSpy } = installMockedPreload({
      onStartStream: (requestId, emit) => {
        startSpy(requestId);
        setTimeout(() => {
          emit({ type: 'delta', requestId, delta: 'Thinking chunk...' });
        }, 10);
      },
    });
    setChatServiceForTesting(new BackendSaarthiChatService());

    render(<App />);
    const textarea = screen.getByLabelText('Message Saarthi');
    fireEvent.change(textarea, { target: { value: 'Long prompt' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    // Duplicate send while busy must be ignored
    await useChatStore.getState().sendMessage('Duplicate concurrent prompt');
    expect(startSpy).toHaveBeenCalledTimes(1);

    await waitFor(() => {
      expect(screen.getByText('Thinking chunk...')).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Stop response' }));
    await waitFor(() => {
      expect(cancelSpy).toHaveBeenCalledTimes(1);
      expect(useChatStore.getState().isStreaming).toBe(false);
    });
  });

  it('renders honest missing-credentials banner and keeps API key inputs absent in Settings', () => {
    installMockedPreload();
    useAppStore.setState({
      aiStatus: {
        provider: 'gemini',
        configured: false,
        ready: false,
        defaultModel: 'gemini-3.8-flash',
        status: 'missing_credentials',
        message: 'Gemini API key is not configured in the local backend environment.',
      },
    });
    setChatServiceForTesting(new BackendSaarthiChatService());

    render(<App />);
    expect(screen.getByText(/Gemini Credentials Not Set/i)).toBeTruthy();
    expect(screen.getByText(/Gemini API key is not configured/i)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /^Settings$/i }));
    fireEvent.click(screen.getByRole('button', { name: /AI Providers/i }));
    expect(screen.queryByPlaceholderText(/api key/i)).toBeNull();
    expect(screen.getByText(/Environment Managed/i)).toBeTruthy();
  });
});
