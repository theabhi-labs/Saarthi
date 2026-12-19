import fs from 'node:fs';
import path from 'node:path';
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { MainChatBridge } from '@main/chatBridge';
import { createMainSessionIdentity } from '@main/sessionIdentity';
import { SidecarSupervisor } from '@main/sidecar';
import {
  DEFAULT_UI_PREFERENCES,
  IPC_CHANNELS,
  type ChatStreamEvent,
  type SaarthiDesktopApi,
} from '@shared/contracts';
import { BackendSaarthiChatService } from '@renderer/services/chatService';
import { setChatServiceForTesting, useChatStore } from '@renderer/stores/useChatStore';

const BACKEND_DIR = path.resolve(__dirname, '../../backend');
const PYTHON_EXE = path.join(BACKEND_DIR, '.venv', 'Scripts', 'python.exe');
const shouldSkipWithoutVenv = !fs.existsSync(PYTHON_EXE) && !process.env['CI'];

describe.skipIf(shouldSkipWithoutVenv)(
  'Phase 4 Controlled E2E: Renderer -> Preload Bridge -> MainChatBridge -> Real FastAPI Sidecar (MockAIProvider)',
  () => {
    let supervisor: SidecarSupervisor;
    let chatBridge: MainChatBridge;
    const prevProvider = process.env['SAARTHI_AI_PROVIDER'];
    const streamListeners = new Set<(event: ChatStreamEvent) => void>();

    let stopPromiseResult: Awaited<ReturnType<SidecarSupervisor['stop']>> | null = null;
    const stopOnce = async () => {
      if (stopPromiseResult !== null) {
        return stopPromiseResult;
      }
      chatBridge.cancelAll();
      stopPromiseResult = await supervisor.stop();
      return stopPromiseResult;
    };

    beforeAll(async () => {
      process.env['SAARTHI_AI_PROVIDER'] = 'mock';
      supervisor = new SidecarSupervisor({
        backendDir: BACKEND_DIR,
        pythonExecutable: PYTHON_EXE,
        startupTimeoutMs: 12_000,
        gracefulShutdownTimeoutMs: 3_500,
        beforeStop: () => {
          chatBridge.cancelAll();
        },
      });
      const sessionIdentity = createMainSessionIdentity();
      chatBridge = new MainChatBridge(() => supervisor.getConnectionConfig(), sessionIdentity);

      const status = await supervisor.start();
      expect(status.state).toBe('ready');

      // Wire narrow Preload-shaped bridge directly to MainChatBridge in memory (zero token exposed).
      const bridgeStub: SaarthiDesktopApi = {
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
          getStatus: () => chatBridge.getAiStatus(),
        },
        chat: {
          startStream: (payload) =>
            Promise.resolve(
              chatBridge.startStream(payload, {
                isDestroyed: () => false,
                send: (channel: string, data: unknown) => {
                  if (channel === IPC_CHANNELS.CHAT_STREAM_EVENT) {
                    const evt = data as ChatStreamEvent;
                    for (const cb of streamListeners) {
                      cb(evt);
                    }
                  }
                },
              })
            ),
          cancelStream: (requestId) => chatBridge.cancelStream(requestId),
          onStreamEvent: (listener) => {
            streamListeners.add(listener);
            return () => {
              streamListeners.delete(listener);
            };
          },
        },
        preferences: {
          get: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true }),
          update: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true }),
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
              checkedAt: new Date().toISOString(),
              message: 'Healthy',
            }),
          getSidecarStatus: () => Promise.resolve(supervisor.getStatus()),
          restartSidecar: () => supervisor.restart(),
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
          list: () =>
            Promise.resolve({ items: [], page: 1, pageSize: 20, total: 0, totalPages: 0 }),
          update: () => Promise.reject(new Error('Stubbed out')),
          delete: () => Promise.reject(new Error('Stubbed out')),
          search: () => Promise.resolve({ query: '', items: [], totalReturned: 0 }),
          listProposals: () => Promise.resolve({ items: [], total: 0 }),
          approveProposal: () => Promise.reject(new Error('Stubbed out')),
          dismissProposal: () => Promise.reject(new Error('Stubbed out')),
        },
        windowControls: {
          minimize: async () => {},
          toggleMaximize: async () => {},
          close: async () => {},
        },
      };

      (window as unknown as { saarthiDesktop?: SaarthiDesktopApi }).saarthiDesktop = bridgeStub;
    }, 20_000);

    beforeEach(() => {
      useChatStore.setState({ messages: [], isThinking: false, isStreaming: false, error: null });
      setChatServiceForTesting(new BackendSaarthiChatService());
    });

    afterAll(async () => {
      await stopOnce();
      setChatServiceForTesting(null);
      delete (window as unknown as { saarthiDesktop?: SaarthiDesktopApi }).saarthiDesktop;
      if (prevProvider === undefined) {
        delete process.env['SAARTHI_AI_PROVIDER'];
      } else {
        process.env['SAARTHI_AI_PROVIDER'] = prevProvider;
      }
    });

    it('authenticates status query and streams genuine SSE chunks end-to-end into Zustand state', async () => {
      const aiStatus = await window.saarthiDesktop?.ai.getStatus();
      expect(aiStatus?.provider).toBe('mock');
      expect(aiStatus?.ready).toBe(true);
      expect(aiStatus?.defaultModel).toBe('mock-saarthi-v1');

      await useChatStore.getState().sendMessage('Namaste Saarthi, kaise ho?');

      const state = useChatStore.getState();
      expect(state.error).toBeNull();
      expect(state.isThinking).toBe(false);
      expect(state.isStreaming).toBe(false);
      expect(state.messages).toHaveLength(2);
      expect(state.messages[0]?.role).toBe('user');
      expect(state.messages[1]?.role).toBe('assistant');
      expect(state.messages[1]?.content).toContain('(Mock Provider');
      expect(state.messages[1]?.content).toContain('Namaste Saarthi');
      expect(state.messages[1]?.model).toBe('mock-saarthi-v1');
      expect(chatBridge.getActiveStreamCount()).toBe(0);
    }, 15_000);

    it('gracefully shuts down the live FastAPI sidecar via authenticated shutdown endpoint without taskkill fallback', async () => {
      const stopResult = await stopOnce();
      expect(stopResult).toEqual({ graceful: true, forcedFallback: false });
      expect(supervisor.getStatus().state).toBe('stopped');
      expect(supervisor.getConnectionConfig()).toBeNull();
    }, 10_000);
  }
);
