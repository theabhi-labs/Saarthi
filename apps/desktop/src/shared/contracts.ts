export type ThemeMode = 'dark' | 'light';

export type ReducedMotionMode = 'system' | 'always' | 'off';

export type VoiceLanguage = 'auto' | 'hi' | 'en';

export type VoiceSessionState =
  | 'IDLE'
  | 'REQUESTING_PERMISSION'
  | 'LISTENING'
  | 'STOPPING_RECORDING'
  | 'TRANSCRIBING'
  | 'AWAITING_CONFIRMATION'
  | 'PROCESSING'
  | 'SPEAKING'
  | 'INTERRUPTED'
  | 'ERROR';

export interface UiPreferences {
  sidebarCollapsed: boolean;
  theme: ThemeMode;
  reducedMotionMode: ReducedMotionMode;
  onboardingCompleted: boolean;
  closeToTray: boolean;
  voiceInputEnabled: boolean;
  voiceOutputEnabled: boolean;
  voiceLanguage: VoiceLanguage;
  voiceId: string | null;
  voiceSpeed: number;
  autoSendVoiceTranscript: boolean;
}

export const DEFAULT_UI_PREFERENCES: UiPreferences = {
  sidebarCollapsed: false,
  theme: 'dark',
  reducedMotionMode: 'system',
  onboardingCompleted: false,
  closeToTray: false,
  voiceInputEnabled: true,
  voiceOutputEnabled: true,
  voiceLanguage: 'auto',
  voiceId: null,
  voiceSpeed: 1.0,
  autoSendVoiceTranscript: false,
};

export interface AppRuntimeInfo {
  appName: 'Saarthi';
  appVersion: string;
  platform: string;
  totalRamGb: number;
  systemReducedMotion: boolean;
}

export interface BackendHealthStatus {
  reachable: boolean;
  status: 'healthy' | 'unreachable' | 'error';
  version?: string;
  checkedAt: string;
  message: string;
}

export type SidecarLifecycleState =
  'stopped' | 'starting' | 'ready' | 'stopping' | 'failed' | 'restarting';

export interface SidecarStatusPayload {
  state: SidecarLifecycleState;
  restartCount: number;
  lastError: string | null;
  startedAt: string | null;
  updatedAt: string;
}

export type AiStatusCode =
  | 'ready'
  | 'mock_mode'
  | 'missing_credentials'
  | 'invalid_credentials'
  | 'sidecar_unavailable'
  | 'error';

export interface AiProviderStatusPayload {
  provider: string;
  configured: boolean;
  ready: boolean;
  defaultModel: string;
  status: AiStatusCode;
  message: string;
}

export interface ChatTurnInput {
  role: 'user' | 'assistant';
  content: string;
}

export interface ChatStreamRequestPayload {
  requestId: string;
  message: string;
  history: ChatTurnInput[];
  model?: string;
}

export interface ChatStreamAck {
  accepted: boolean;
  requestId: string;
}

export interface ChatCancelAck {
  cancelled: boolean;
  requestId: string;
}

export interface ChatUsagePayload {
  inputTokens: number | null;
  outputTokens: number | null;
  totalTokens: number | null;
}

export type ChatStreamEvent =
  | {
      type: 'delta';
      requestId: string;
      delta: string;
    }
  | {
      type: 'complete';
      requestId: string;
      provider: string;
      model: string;
      finishReason: string | null;
      usage: ChatUsagePayload | null;
    }
  | {
      type: 'error';
      requestId: string;
      code: string;
      message: string;
      retryable: boolean;
    };

export interface VoiceOption {
  id: string;
  name: string;
  language: string;
  gender: string;
  isDefault: boolean;
}

export interface VoiceCatalogPayload {
  provider: string;
  voices: VoiceOption[];
  hindiAvailable: boolean;
  fallbackNotice: string | null;
}

export interface VoiceCaptureIntentPayload {
  sessionId: string;
  active: boolean;
}

export interface VoiceCaptureIntentAck {
  authorized: boolean;
  sessionId: string;
  reason?: string;
}

export interface VoiceTranscribePayload {
  sessionId: string;
  audioBase64: string;
  mimeType: 'audio/wav';
  durationMs: number;
  language: VoiceLanguage;
}

export interface VoiceTranscribeResult {
  sessionId: string;
  transcript: string;
  languageDetected: string;
  provider: string;
  model: string;
  durationMs: number;
}

export interface VoiceSynthesizePayload {
  sessionId: string;
  text: string;
  voiceId?: string | null;
  languageHint: VoiceLanguage;
  speed: number;
}

export interface VoiceSynthesizeResult {
  sessionId: string;
  audioBase64: string;
  mimeType: 'audio/wav';
  voiceId: string;
  voiceName: string;
  voiceLanguage: string;
  provider: string;
  fallbackUsed: boolean;
  fallbackReason: string | null;
}

export interface VoiceCancelAck {
  sessionId: string;
  cancelled: boolean;
}

export const IPC_CHANNELS = {
  APP_GET_INFO: 'saarthi:app:getInfo',
  PREFERENCES_GET: 'saarthi:preferences:get',
  PREFERENCES_UPDATE: 'saarthi:preferences:update',
  ONBOARDING_COMPLETE: 'saarthi:onboarding:complete',
  ONBOARDING_RESET: 'saarthi:onboarding:reset',
  SYSTEM_CHECK_BACKEND: 'saarthi:system:checkBackendHealth',
  SYSTEM_GET_SIDECAR_STATUS: 'saarthi:system:getSidecarStatus',
  SYSTEM_RESTART_SIDECAR: 'saarthi:system:restartSidecar',
  SYSTEM_SIDECAR_STATUS_EVENT: 'saarthi:system:sidecarStatusEvent',
  AI_GET_STATUS: 'saarthi:ai:getStatus',
  CHAT_START_STREAM: 'saarthi:chat:startStream',
  CHAT_CANCEL_STREAM: 'saarthi:chat:cancelStream',
  CHAT_STREAM_EVENT: 'saarthi:chat:streamEvent',
  VOICE_SET_CAPTURE_INTENT: 'saarthi:voice:setCaptureIntent',
  VOICE_GET_VOICES: 'saarthi:voice:getVoices',
  VOICE_TRANSCRIBE: 'saarthi:voice:transcribe',
  VOICE_SYNTHESIZE: 'saarthi:voice:synthesize',
  VOICE_CANCEL: 'saarthi:voice:cancel',
  WINDOW_MINIMIZE: 'saarthi:window:minimize',
  WINDOW_TOGGLE_MAXIMIZE: 'saarthi:window:toggleMaximize',
  WINDOW_CLOSE: 'saarthi:window:close',
} as const;

export interface SaarthiDesktopApi {
  readonly phase: string;
  app: {
    getInfo: () => Promise<AppRuntimeInfo>;
  };
  ai: {
    getStatus: () => Promise<AiProviderStatusPayload>;
  };
  chat: {
    startStream: (payload: ChatStreamRequestPayload) => Promise<ChatStreamAck>;
    cancelStream: (requestId: string) => Promise<ChatCancelAck>;
    onStreamEvent: (listener: (event: ChatStreamEvent) => void) => () => void;
  };
  voice: {
    setCaptureIntent: (payload: VoiceCaptureIntentPayload) => Promise<VoiceCaptureIntentAck>;
    getVoices: () => Promise<VoiceCatalogPayload>;
    transcribe: (payload: VoiceTranscribePayload) => Promise<VoiceTranscribeResult>;
    synthesize: (payload: VoiceSynthesizePayload) => Promise<VoiceSynthesizeResult>;
    cancel: (sessionId: string) => Promise<VoiceCancelAck>;
  };
  preferences: {
    get: () => Promise<UiPreferences>;
    update: (patch: Partial<UiPreferences>) => Promise<UiPreferences>;
  };
  onboarding: {
    complete: () => Promise<UiPreferences>;
    reset: () => Promise<UiPreferences>;
  };
  system: {
    checkBackendHealth: () => Promise<BackendHealthStatus>;
    getSidecarStatus: () => Promise<SidecarStatusPayload>;
    restartSidecar: () => Promise<SidecarStatusPayload>;
    onSidecarStatus: (listener: (status: SidecarStatusPayload) => void) => () => void;
  };
  windowControls: {
    minimize: () => Promise<void>;
    toggleMaximize: () => Promise<void>;
    close: () => Promise<void>;
  };
}
