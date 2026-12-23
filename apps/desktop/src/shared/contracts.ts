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

export interface ChatCitationItem {
  schemaVersion: 1;
  citationId: string;
  orderIndex: number;
  category: string;
  label: string;
  updatedAt: string;
  pinned: boolean;
}

export type ChatStreamEvent =
  | {
      type: 'delta';
      requestId: string;
      delta: string;
    }
  | {
      type: 'citations';
      requestId: string;
      schemaVersion: 1;
      attributionMode: 'context_provided';
      citations: ChatCitationItem[];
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

export type MemoryCategory =
  | 'preference'
  | 'personal_context'
  | 'project_context'
  | 'goal'
  | 'fact'
  | 'workflow'
  | 'alias'
  | 'other';

export type MemoryStatus = 'pending' | 'active' | 'superseded';

export interface MemoryProvenance {
  sourceConversationId: string | null;
  sourceMessageId: string | null;
  approvalSource: string;
}

export interface MemoryItemPayload {
  id: string;
  category: MemoryCategory;
  content: string;
  entities: string[];
  isPinned: boolean;
  confidence: number;
  status: MemoryStatus;
  sensitivity: string;
  expiresAt: string | null;
  lastRecalledAt: string | null;
  createdAt: string;
  updatedAt: string;
  provenance: MemoryProvenance;
}

export interface MemoryCreateInput {
  category: string;
  content: string;
  entities?: string[];
  sourceConversationId?: string | null;
  sourceMessageId?: string | null;
  isPinned?: boolean;
  confidence?: number;
  expiresAt?: string | null;
  sensitiveConsentAcknowledged?: boolean;
}

export interface MemoryUpdateInput {
  memoryId: string;
  category?: string;
  content?: string;
  entities?: string[];
  isPinned?: boolean;
  status?: 'active' | 'superseded';
  expiresAt?: string | null;
  clearExpiresAt?: boolean;
  sensitiveConsentAcknowledged?: boolean;
}

export interface MemoryDeleteInput {
  memoryId: string;
}

export interface MemoryListInput {
  category?: string | null;
  status?: MemoryStatus | null;
  page?: number;
  pageSize?: number;
}

export interface MemoryListPayload {
  items: MemoryItemPayload[];
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
}

export interface MemorySearchInput {
  query: string;
  category?: string | null;
  status?: MemoryStatus | null;
  limit?: number;
}

export interface MemorySearchPayload {
  query: string;
  items: Array<{ memory: MemoryItemPayload; relevanceScore: number }>;
  totalReturned: number;
}

export interface MemoryDeleteResult {
  id: string;
  deleted: boolean;
}

export interface MemoryProposalPayload {
  proposalId: string;
  category: MemoryCategory;
  content: string;
  entities: string[];
  confidence: number;
  reason: string;
  sourceTurnId: string;
  sourceConversationId: string | null;
  sourceMessageId: string | null;
  createdAt: string;
  status: 'pending';
}

export interface MemoryProposalListPayload {
  items: MemoryProposalPayload[];
  total: number;
}

export interface MemoryProposalApproveInput {
  proposalId: string;
  category?: string;
  content?: string;
  entities?: string[];
  isPinned?: boolean;
  expiresAt?: string | null;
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
  MEMORY_CREATE: 'saarthi:memory:create',
  MEMORY_GET: 'saarthi:memory:get',
  MEMORY_LIST: 'saarthi:memory:list',
  MEMORY_UPDATE: 'saarthi:memory:update',
  MEMORY_DELETE: 'saarthi:memory:delete',
  MEMORY_SEARCH: 'saarthi:memory:search',
  MEMORY_PROPOSALS_LIST: 'saarthi:memory:listProposals',
  MEMORY_PROPOSALS_APPROVE: 'saarthi:memory:approveProposal',
  MEMORY_PROPOSALS_DISMISS: 'saarthi:memory:dismissProposal',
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
  memory: {
    create: (payload: MemoryCreateInput) => Promise<MemoryItemPayload>;
    get: (memoryId: string) => Promise<MemoryItemPayload>;
    list: (payload?: MemoryListInput) => Promise<MemoryListPayload>;
    update: (payload: MemoryUpdateInput) => Promise<MemoryItemPayload>;
    delete: (payload: MemoryDeleteInput) => Promise<MemoryDeleteResult>;
    search: (payload: MemorySearchInput) => Promise<MemorySearchPayload>;
    listProposals: () => Promise<MemoryProposalListPayload>;
    approveProposal: (payload: MemoryProposalApproveInput) => Promise<MemoryItemPayload>;
    dismissProposal: (proposalId: string) => Promise<MemoryDeleteResult>;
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
