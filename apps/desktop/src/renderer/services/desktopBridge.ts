import {
  DEFAULT_UI_PREFERENCES,
  type AiProviderStatusPayload,
  type AppRuntimeInfo,
  type BackendHealthStatus,
  type ChatCancelAck,
  type ChatStreamAck,
  type ChatStreamEvent,
  type ChatStreamRequestPayload,
  type SaarthiDesktopApi,
  type SidecarStatusPayload,
  type UiPreferences,
  type VoiceCancelAck,
  type VoiceCaptureIntentAck,
  type VoiceCaptureIntentPayload,
  type VoiceCatalogPayload,
  type VoiceSynthesizePayload,
  type VoiceSynthesizeResult,
  type VoiceTranscribePayload,
  type VoiceTranscribeResult,
} from '@shared/contracts';
import '@renderer/types';

function getBridge(): SaarthiDesktopApi | undefined {
  return window.saarthiDesktop;
}

export const desktopBridge = {
  isElectronAvailable(): boolean {
    return getBridge() !== undefined;
  },

  async getAppInfo(): Promise<AppRuntimeInfo> {
    const bridge = getBridge();
    if (!bridge) {
      return {
        appName: 'Saarthi',
        appVersion: '0.2.0-preview',
        platform: 'browser',
        totalRamGb: 8,
        systemReducedMotion: false,
      };
    }
    return bridge.app.getInfo();
  },

  async getPreferences(): Promise<UiPreferences> {
    const bridge = getBridge();
    if (!bridge) {
      return { ...DEFAULT_UI_PREFERENCES };
    }
    return bridge.preferences.get();
  },

  async updatePreferences(patch: Partial<UiPreferences>): Promise<UiPreferences> {
    const bridge = getBridge();
    if (!bridge) {
      return { ...DEFAULT_UI_PREFERENCES, ...patch };
    }
    return bridge.preferences.update(patch);
  },

  async completeOnboarding(): Promise<UiPreferences> {
    const bridge = getBridge();
    if (!bridge) {
      return { ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true };
    }
    return bridge.onboarding.complete();
  },

  async resetOnboarding(): Promise<UiPreferences> {
    const bridge = getBridge();
    if (!bridge) {
      return { ...DEFAULT_UI_PREFERENCES, onboardingCompleted: false };
    }
    return bridge.onboarding.reset();
  },

  async checkBackendHealth(): Promise<BackendHealthStatus> {
    const bridge = getBridge();
    if (!bridge) {
      return {
        reachable: false,
        status: 'unreachable',
        checkedAt: new Date().toISOString(),
        message: 'Running in browser preview without Electron Main bridge.',
      };
    }
    return bridge.system.checkBackendHealth();
  },

  async getSidecarStatus(): Promise<SidecarStatusPayload> {
    const bridge = getBridge();
    if (!bridge) {
      return {
        state: 'stopped',
        restartCount: 0,
        lastError: null,
        startedAt: null,
        updatedAt: new Date().toISOString(),
      };
    }
    return bridge.system.getSidecarStatus();
  },

  async restartSidecar(): Promise<SidecarStatusPayload> {
    const bridge = getBridge();
    if (!bridge) {
      return {
        state: 'stopped',
        restartCount: 0,
        lastError: 'Electron Main bridge is not active in browser preview.',
        startedAt: null,
        updatedAt: new Date().toISOString(),
      };
    }
    return bridge.system.restartSidecar();
  },

  onSidecarStatus(listener: (status: SidecarStatusPayload) => void): () => void {
    const bridge = getBridge();
    if (!bridge) {
      return () => {};
    }
    return bridge.system.onSidecarStatus(listener);
  },

  async getAiStatus(): Promise<AiProviderStatusPayload> {
    const bridge = getBridge();
    if (!bridge) {
      return {
        provider: 'mock-preview',
        configured: false,
        ready: false,
        defaultModel: 'unavailable',
        status: 'sidecar_unavailable',
        message: 'Running in browser preview without Electron Main bridge.',
      };
    }
    return bridge.ai.getStatus();
  },

  async startChatStream(payload: ChatStreamRequestPayload): Promise<ChatStreamAck> {
    const bridge = getBridge();
    if (!bridge) {
      throw new Error('Electron Main chat bridge is unavailable in browser preview.');
    }
    return bridge.chat.startStream(payload);
  },

  async cancelChatStream(requestId: string): Promise<ChatCancelAck> {
    const bridge = getBridge();
    if (!bridge) {
      return { cancelled: false, requestId };
    }
    return bridge.chat.cancelStream(requestId);
  },

  onChatStreamEvent(listener: (event: ChatStreamEvent) => void): () => void {
    const bridge = getBridge();
    if (!bridge) {
      return () => {};
    }
    return bridge.chat.onStreamEvent(listener);
  },

  async setVoiceCaptureIntent(payload: VoiceCaptureIntentPayload): Promise<VoiceCaptureIntentAck> {
    const bridge = getBridge();
    if (!bridge) {
      return {
        authorized: false,
        sessionId: payload.sessionId,
        reason: 'Voice capture requires the Electron desktop shell.',
      };
    }
    return bridge.voice.setCaptureIntent(payload);
  },

  async getVoiceCatalog(): Promise<VoiceCatalogPayload> {
    const bridge = getBridge();
    if (!bridge) {
      return {
        provider: 'browser-preview',
        voices: [],
        hindiAvailable: false,
        fallbackNotice: 'Voice synthesis runs inside the Electron + Python sidecar shell.',
      };
    }
    return bridge.voice.getVoices();
  },

  async transcribeVoice(payload: VoiceTranscribePayload): Promise<VoiceTranscribeResult> {
    const bridge = getBridge();
    if (!bridge) {
      throw new Error('Speech transcription requires the Electron desktop shell.');
    }
    return bridge.voice.transcribe(payload);
  },

  async synthesizeVoice(payload: VoiceSynthesizePayload): Promise<VoiceSynthesizeResult> {
    const bridge = getBridge();
    if (!bridge) {
      throw new Error('Speech synthesis requires the Electron desktop shell.');
    }
    return bridge.voice.synthesize(payload);
  },

  async cancelVoiceSession(sessionId: string): Promise<VoiceCancelAck> {
    const bridge = getBridge();
    if (!bridge) {
      return { sessionId, cancelled: false };
    }
    return bridge.voice.cancel(sessionId);
  },
};
