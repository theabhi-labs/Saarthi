import { contextBridge, ipcRenderer, type IpcRendererEvent } from 'electron';
import {
  IPC_CHANNELS,
  type AiProviderStatusPayload,
  type AppRuntimeInfo,
  type BackendHealthStatus,
  type ChatCancelAck,
  type ChatStreamAck,
  type ChatStreamEvent,
  type ChatStreamRequestPayload,
  type MemoryCreateInput,
  type MemoryDeleteInput,
  type MemoryDeleteResult,
  type MemoryItemPayload,
  type MemoryListInput,
  type MemoryListPayload,
  type MemoryProposalApproveInput,
  type MemoryProposalListPayload,
  type MemorySearchInput,
  type MemorySearchPayload,
  type MemoryUpdateInput,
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
} from '../shared/contracts';

/**
 * Saarthi Phase 5 Preload Bridge.
 * Exposes ONLY narrowly scoped, typed domain operations via contextBridge.
 * Never exposes raw ipcRenderer, arbitrary channel invocation, Node APIs,
 * backend ports, or authentication tokens (NFR-010, NFR-016).
 */
const saarthiDesktopApi: SaarthiDesktopApi = {
  phase: 'phase-5-voice-intelligence',
  app: {
    getInfo: () => ipcRenderer.invoke(IPC_CHANNELS.APP_GET_INFO) as Promise<AppRuntimeInfo>,
  },
  ai: {
    getStatus: () =>
      ipcRenderer.invoke(IPC_CHANNELS.AI_GET_STATUS) as Promise<AiProviderStatusPayload>,
  },
  chat: {
    startStream: (payload: ChatStreamRequestPayload) =>
      ipcRenderer.invoke(IPC_CHANNELS.CHAT_START_STREAM, payload) as Promise<ChatStreamAck>,
    cancelStream: (requestId: string) =>
      ipcRenderer.invoke(IPC_CHANNELS.CHAT_CANCEL_STREAM, requestId) as Promise<ChatCancelAck>,
    onStreamEvent: (listener: (event: ChatStreamEvent) => void) => {
      const wrapped = (_ipcEvent: IpcRendererEvent, event: ChatStreamEvent): void => {
        listener(event);
      };
      ipcRenderer.on(IPC_CHANNELS.CHAT_STREAM_EVENT, wrapped);
      return () => {
        ipcRenderer.removeListener(IPC_CHANNELS.CHAT_STREAM_EVENT, wrapped);
      };
    },
  },
  voice: {
    setCaptureIntent: (payload: VoiceCaptureIntentPayload) =>
      ipcRenderer.invoke(
        IPC_CHANNELS.VOICE_SET_CAPTURE_INTENT,
        payload
      ) as Promise<VoiceCaptureIntentAck>,
    getVoices: () =>
      ipcRenderer.invoke(IPC_CHANNELS.VOICE_GET_VOICES) as Promise<VoiceCatalogPayload>,
    transcribe: (payload: VoiceTranscribePayload) =>
      ipcRenderer.invoke(IPC_CHANNELS.VOICE_TRANSCRIBE, payload) as Promise<VoiceTranscribeResult>,
    synthesize: (payload: VoiceSynthesizePayload) =>
      ipcRenderer.invoke(IPC_CHANNELS.VOICE_SYNTHESIZE, payload) as Promise<VoiceSynthesizeResult>,
    cancel: (sessionId: string) =>
      ipcRenderer.invoke(IPC_CHANNELS.VOICE_CANCEL, sessionId) as Promise<VoiceCancelAck>,
  },
  memory: {
    create: (payload: MemoryCreateInput) =>
      ipcRenderer.invoke(IPC_CHANNELS.MEMORY_CREATE, payload) as Promise<MemoryItemPayload>,
    get: (memoryId: string) =>
      ipcRenderer.invoke(IPC_CHANNELS.MEMORY_GET, memoryId) as Promise<MemoryItemPayload>,
    list: (payload?: MemoryListInput) =>
      ipcRenderer.invoke(IPC_CHANNELS.MEMORY_LIST, payload) as Promise<MemoryListPayload>,
    update: (payload: MemoryUpdateInput) =>
      ipcRenderer.invoke(IPC_CHANNELS.MEMORY_UPDATE, payload) as Promise<MemoryItemPayload>,
    delete: (payload: MemoryDeleteInput) =>
      ipcRenderer.invoke(IPC_CHANNELS.MEMORY_DELETE, payload) as Promise<MemoryDeleteResult>,
    search: (payload: MemorySearchInput) =>
      ipcRenderer.invoke(IPC_CHANNELS.MEMORY_SEARCH, payload) as Promise<MemorySearchPayload>,
    listProposals: () =>
      ipcRenderer.invoke(IPC_CHANNELS.MEMORY_PROPOSALS_LIST) as Promise<MemoryProposalListPayload>,
    approveProposal: (payload: MemoryProposalApproveInput) =>
      ipcRenderer.invoke(
        IPC_CHANNELS.MEMORY_PROPOSALS_APPROVE,
        payload
      ) as Promise<MemoryItemPayload>,
    dismissProposal: (proposalId: string) =>
      ipcRenderer.invoke(
        IPC_CHANNELS.MEMORY_PROPOSALS_DISMISS,
        proposalId
      ) as Promise<MemoryDeleteResult>,
  },
  preferences: {
    get: () => ipcRenderer.invoke(IPC_CHANNELS.PREFERENCES_GET) as Promise<UiPreferences>,
    update: (patch) =>
      ipcRenderer.invoke(IPC_CHANNELS.PREFERENCES_UPDATE, patch) as Promise<UiPreferences>,
  },
  onboarding: {
    complete: () => ipcRenderer.invoke(IPC_CHANNELS.ONBOARDING_COMPLETE) as Promise<UiPreferences>,
    reset: () => ipcRenderer.invoke(IPC_CHANNELS.ONBOARDING_RESET) as Promise<UiPreferences>,
  },
  system: {
    checkBackendHealth: () =>
      ipcRenderer.invoke(IPC_CHANNELS.SYSTEM_CHECK_BACKEND) as Promise<BackendHealthStatus>,
    getSidecarStatus: () =>
      ipcRenderer.invoke(IPC_CHANNELS.SYSTEM_GET_SIDECAR_STATUS) as Promise<SidecarStatusPayload>,
    restartSidecar: () =>
      ipcRenderer.invoke(IPC_CHANNELS.SYSTEM_RESTART_SIDECAR) as Promise<SidecarStatusPayload>,
    onSidecarStatus: (listener: (status: SidecarStatusPayload) => void) => {
      const wrapped = (_ipcEvent: IpcRendererEvent, status: SidecarStatusPayload): void => {
        listener(status);
      };
      ipcRenderer.on(IPC_CHANNELS.SYSTEM_SIDECAR_STATUS_EVENT, wrapped);
      return () => {
        ipcRenderer.removeListener(IPC_CHANNELS.SYSTEM_SIDECAR_STATUS_EVENT, wrapped);
      };
    },
  },
  windowControls: {
    minimize: () => ipcRenderer.invoke(IPC_CHANNELS.WINDOW_MINIMIZE) as Promise<void>,
    toggleMaximize: () => ipcRenderer.invoke(IPC_CHANNELS.WINDOW_TOGGLE_MAXIMIZE) as Promise<void>,
    close: () => ipcRenderer.invoke(IPC_CHANNELS.WINDOW_CLOSE) as Promise<void>,
  },
};

contextBridge.exposeInMainWorld('saarthiDesktop', saarthiDesktopApi);
