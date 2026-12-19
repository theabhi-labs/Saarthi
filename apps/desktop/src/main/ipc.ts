import { app, BrowserWindow, ipcMain, nativeTheme, type IpcMainInvokeEvent } from 'electron';
import os from 'node:os';
import {
  IPC_CHANNELS,
  type AiProviderStatusPayload,
  type AppRuntimeInfo,
  type BackendHealthStatus,
  type ChatCancelAck,
  type ChatStreamAck,
  type MemoryDeleteResult,
  type MemoryItemPayload,
  type MemoryListPayload,
  type MemoryProposalListPayload,
  type MemorySearchPayload,
  type SidecarStatusPayload,
  type UiPreferences,
  type VoiceCancelAck,
  type VoiceCaptureIntentAck,
  type VoiceCatalogPayload,
  type VoiceSynthesizeResult,
  type VoiceTranscribeResult,
} from '../shared/contracts';
import { checkLocalBackendHealth } from './backendHealth';
import type { MainChatBridge } from './chatBridge';
import type { MainMemoryBridge } from './memoryBridge';
import { PreferencesStore } from './preferences';
import {
  isTrustedIpcSender,
  validateChatStreamPayload,
  validateMemoryCreatePayload,
  validateMemoryDeletePayload,
  validateMemoryId,
  validateMemoryListPayload,
  validateMemoryProposalApprovePayload,
  validateMemorySearchPayload,
  validateMemoryUpdatePayload,
  validateRequestId,
  validateVoiceCaptureIntentPayload,
  validateVoiceSynthesizePayload,
  validateVoiceTranscribePayload,
} from './security';
import type { SidecarSupervisor } from './sidecar';
import type { MainVoiceBridge } from './voiceBridge';
import type { VoicePermissionManager } from './voicePermissions';

export interface IpcDependencies {
  devOrigin: string | null;
  bundledIndexPath: string;
  preferencesStore: PreferencesStore;
  getMainWindow: () => BrowserWindow | null;
  sidecarSupervisor: SidecarSupervisor;
  chatBridge: MainChatBridge;
  voiceBridge: MainVoiceBridge;
  memoryBridge: MainMemoryBridge;
  voicePermissions: VoicePermissionManager;
}

function assertTrustedSender(
  event: IpcMainInvokeEvent,
  devOrigin: string | null,
  bundledIndexPath: string
): void {
  const senderUrl = event.senderFrame?.url;
  if (!isTrustedIpcSender(senderUrl, devOrigin, bundledIndexPath)) {
    throw new Error('Rejected IPC call from untrusted sender origin.');
  }
}

export function registerIpcHandlers(deps: IpcDependencies): void {
  const {
    devOrigin,
    bundledIndexPath,
    preferencesStore,
    getMainWindow,
    sidecarSupervisor,
    chatBridge,
    voiceBridge,
    memoryBridge,
    voicePermissions,
  } = deps;

  ipcMain.handle(IPC_CHANNELS.APP_GET_INFO, (event): AppRuntimeInfo => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    return {
      appName: 'Saarthi',
      appVersion: app.getVersion(),
      platform: process.platform,
      totalRamGb: Math.round((os.totalmem() / 1024 ** 3) * 10) / 10,
      systemReducedMotion: nativeTheme.shouldUseHighContrastColors ? true : false,
    };
  });

  ipcMain.handle(IPC_CHANNELS.PREFERENCES_GET, async (event): Promise<UiPreferences> => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    return preferencesStore.load();
  });

  ipcMain.handle(
    IPC_CHANNELS.PREFERENCES_UPDATE,
    async (event, rawPatch: unknown): Promise<UiPreferences> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const updated = await preferencesStore.update(rawPatch);
      if (!updated.voiceInputEnabled) {
        voicePermissions.revokeLease();
      }
      return updated;
    }
  );

  ipcMain.handle(IPC_CHANNELS.ONBOARDING_COMPLETE, async (event): Promise<UiPreferences> => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    return preferencesStore.update({ onboardingCompleted: true });
  });

  ipcMain.handle(IPC_CHANNELS.ONBOARDING_RESET, async (event): Promise<UiPreferences> => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    return preferencesStore.update({ onboardingCompleted: false });
  });

  ipcMain.handle(IPC_CHANNELS.SYSTEM_CHECK_BACKEND, async (event): Promise<BackendHealthStatus> => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    const conn = sidecarSupervisor.getConnectionConfig();
    if (!conn) {
      const sidecarStatus = sidecarSupervisor.getStatus();
      return {
        reachable: false,
        status: sidecarStatus.state === 'failed' ? 'error' : 'unreachable',
        checkedAt: new Date().toISOString(),
        message:
          sidecarStatus.lastError ?? `Python AI sidecar is currently ${sidecarStatus.state}.`,
      };
    }
    return checkLocalBackendHealth(conn.port);
  });

  ipcMain.handle(IPC_CHANNELS.SYSTEM_GET_SIDECAR_STATUS, (event): SidecarStatusPayload => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    return sidecarSupervisor.getStatus();
  });

  ipcMain.handle(
    IPC_CHANNELS.SYSTEM_RESTART_SIDECAR,
    async (event): Promise<SidecarStatusPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      chatBridge.cancelAll();
      return sidecarSupervisor.restart();
    }
  );

  ipcMain.handle(IPC_CHANNELS.AI_GET_STATUS, async (event): Promise<AiProviderStatusPayload> => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    return chatBridge.getAiStatus();
  });

  ipcMain.handle(IPC_CHANNELS.CHAT_START_STREAM, (event, rawPayload: unknown): ChatStreamAck => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    const payload = validateChatStreamPayload(rawPayload);
    return chatBridge.startStream(payload, event.sender);
  });

  ipcMain.handle(
    IPC_CHANNELS.CHAT_CANCEL_STREAM,
    async (event, rawRequestId: unknown): Promise<ChatCancelAck> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const requestId = validateRequestId(rawRequestId);
      return chatBridge.cancelStream(requestId);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.VOICE_SET_CAPTURE_INTENT,
    async (event, rawPayload: unknown): Promise<VoiceCaptureIntentAck> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const intent = validateVoiceCaptureIntentPayload(rawPayload);
      if (!intent.active) {
        voicePermissions.revokeLease(intent.sessionId);
        return { authorized: false, sessionId: intent.sessionId };
      }
      await preferencesStore.load();
      const auth = voicePermissions.authorizePtt(intent.sessionId, event.sender);
      return {
        authorized: auth.authorized,
        sessionId: intent.sessionId,
        ...(auth.reason !== undefined ? { reason: auth.reason } : {}),
      };
    }
  );

  ipcMain.handle(IPC_CHANNELS.VOICE_GET_VOICES, async (event): Promise<VoiceCatalogPayload> => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    return voiceBridge.getVoices();
  });

  ipcMain.handle(
    IPC_CHANNELS.VOICE_TRANSCRIBE,
    async (event, rawPayload: unknown): Promise<VoiceTranscribeResult> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateVoiceTranscribePayload(rawPayload);
      voicePermissions.revokeLease(payload.sessionId);
      return voiceBridge.transcribe(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.VOICE_SYNTHESIZE,
    async (event, rawPayload: unknown): Promise<VoiceSynthesizeResult> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateVoiceSynthesizePayload(rawPayload);
      return voiceBridge.synthesize(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.VOICE_CANCEL,
    async (event, rawSessionId: unknown): Promise<VoiceCancelAck> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const sessionId = validateRequestId(rawSessionId);
      voicePermissions.revokeLease(sessionId);
      return voiceBridge.cancelSession(sessionId);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_CREATE,
    async (event, rawPayload: unknown): Promise<MemoryItemPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateMemoryCreatePayload(rawPayload);
      return memoryBridge.createMemory(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_GET,
    async (event, rawMemoryId: unknown): Promise<MemoryItemPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const memoryId = validateMemoryId(rawMemoryId);
      return memoryBridge.getMemory(memoryId);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_LIST,
    async (event, rawPayload: unknown): Promise<MemoryListPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateMemoryListPayload(rawPayload);
      return memoryBridge.listMemories(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_UPDATE,
    async (event, rawPayload: unknown): Promise<MemoryItemPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateMemoryUpdatePayload(rawPayload);
      return memoryBridge.updateMemory(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_DELETE,
    async (event, rawPayload: unknown): Promise<MemoryDeleteResult> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateMemoryDeletePayload(rawPayload);
      return memoryBridge.deleteMemory(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_SEARCH,
    async (event, rawPayload: unknown): Promise<MemorySearchPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateMemorySearchPayload(rawPayload);
      return memoryBridge.searchMemories(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_PROPOSALS_LIST,
    async (event): Promise<MemoryProposalListPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      return memoryBridge.listProposals();
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_PROPOSALS_APPROVE,
    async (event, rawPayload: unknown): Promise<MemoryItemPayload> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const payload = validateMemoryProposalApprovePayload(rawPayload);
      return memoryBridge.approveProposal(payload);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.MEMORY_PROPOSALS_DISMISS,
    async (event, rawProposalId: unknown): Promise<MemoryDeleteResult> => {
      assertTrustedSender(event, devOrigin, bundledIndexPath);
      const proposalId = validateMemoryId(rawProposalId);
      return memoryBridge.dismissProposal(proposalId);
    }
  );

  ipcMain.handle(IPC_CHANNELS.WINDOW_MINIMIZE, (event): void => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    getMainWindow()?.minimize();
  });

  ipcMain.handle(IPC_CHANNELS.WINDOW_TOGGLE_MAXIMIZE, (event): void => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    const win = getMainWindow();
    if (!win) {
      return;
    }
    if (win.isMaximized()) {
      win.unmaximize();
    } else {
      win.maximize();
    }
  });

  ipcMain.handle(IPC_CHANNELS.WINDOW_CLOSE, (event): void => {
    assertTrustedSender(event, devOrigin, bundledIndexPath);
    getMainWindow()?.close();
  });
}
