import { app, BrowserWindow, ipcMain, nativeTheme, type IpcMainInvokeEvent } from 'electron';
import os from 'node:os';
import {
  IPC_CHANNELS,
  type AiProviderStatusPayload,
  type AppRuntimeInfo,
  type BackendHealthStatus,
  type ChatCancelAck,
  type ChatStreamAck,
  type SidecarStatusPayload,
  type UiPreferences,
} from '../shared/contracts';
import { checkLocalBackendHealth } from './backendHealth';
import type { MainChatBridge } from './chatBridge';
import { PreferencesStore } from './preferences';
import { isTrustedIpcSender, validateChatStreamPayload, validateRequestId } from './security';
import type { SidecarSupervisor } from './sidecar';

export interface IpcDependencies {
  devOrigin: string | null;
  bundledIndexPath: string;
  preferencesStore: PreferencesStore;
  getMainWindow: () => BrowserWindow | null;
  sidecarSupervisor: SidecarSupervisor;
  chatBridge: MainChatBridge;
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
      return preferencesStore.update(rawPatch);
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
