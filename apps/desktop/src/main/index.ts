import { app, BrowserWindow, dialog, session } from 'electron';
import path from 'node:path';
import { IPC_CHANNELS } from '../shared/contracts';
import { MainChatBridge } from './chatBridge';
import { registerIpcHandlers } from './ipc';
import { MainMemoryBridge } from './memoryBridge';
import { PreferencesStore } from './preferences';
import { createMainSessionIdentity } from './sessionIdentity';
import {
  getMainWindowWebPreferences,
  getRendererCspPolicy,
  isAllowedNavigationTarget,
  resolveDevServerUrl,
} from './security';
import { SidecarSupervisor } from './sidecar';
import { MainVoiceBridge } from './voiceBridge';
import { VoicePermissionManager } from './voicePermissions';

let mainWindow: BrowserWindow | null = null;
let sidecarSupervisor: SidecarSupervisor | null = null;
let chatBridge: MainChatBridge | null = null;
let voiceBridge: MainVoiceBridge | null = null;
let memoryBridge: MainMemoryBridge | null = null;
let voicePermissions: VoicePermissionManager | null = null;
let shutdownCompleted = false;
let shutdownInProgress = false;

function createMainWindow(devOrigin: string | null, bundledIndexPath: string): void {
  const preloadPath = path.join(__dirname, '../preload/index.js');

  mainWindow = new BrowserWindow({
    width: 1220,
    height: 780,
    minWidth: 880,
    minHeight: 600,
    show: false,
    backgroundColor: '#070b14',
    title: 'Saarthi',
    webPreferences: getMainWindowWebPreferences(preloadPath),
  });

  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  mainWindow.webContents.on('will-navigate', (event, targetUrl) => {
    if (!isAllowedNavigationTarget(targetUrl, devOrigin, bundledIndexPath)) {
      event.preventDefault();
    }
  });

  mainWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription) => {
    if (!mainWindow || mainWindow.isDestroyed()) {
      return;
    }
    const safeHtml = `<!doctype html><html><body style="background:#070b14;color:#e2e8f0;font-family:system-ui,sans-serif;padding:40px;"><h2>Saarthi failed to load interface</h2><p>Code ${String(errorCode)}: ${errorDescription.replace(/[<>&]/g, '')}</p></body></html>`;
    void mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(safeHtml)}`);
    mainWindow.show();
  });

  mainWindow.once('ready-to-show', () => {
    mainWindow?.show();
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  if (devOrigin !== null) {
    void mainWindow.loadURL(devOrigin);
  } else {
    void mainWindow.loadFile(bundledIndexPath);
  }
}

const singleInstanceLock = app.requestSingleInstanceLock();

if (!singleInstanceLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) {
        mainWindow.restore();
      }
      mainWindow.focus();
    }
  });

  void app.whenReady().then(async () => {
    const devOrigin = resolveDevServerUrl(process.env['VITE_DEV_SERVER_URL'], app.isPackaged);
    const bundledIndexPath = path.join(__dirname, '../renderer/index.html');
    const cspPolicy = getRendererCspPolicy(devOrigin);
    const preferencesStore = new PreferencesStore(app.getPath('userData'));
    await preferencesStore.load();

    voicePermissions = new VoicePermissionManager({
      devOrigin,
      bundledIndexPath,
      isVoiceInputEnabled: () => preferencesStore.getSnapshot().voiceInputEnabled,
    });

    session.defaultSession.setPermissionCheckHandler(
      (webContents, permission, requestingOrigin, details) => {
        if (!voicePermissions) {
          return false;
        }
        return voicePermissions.evaluatePermissionCheck({
          webContentsId: webContents?.id ?? null,
          permission,
          requestingOrigin,
          requestingUrl: details.requestingUrl,
          isMainFrame: details.isMainFrame,
          ...(details.mediaType !== undefined ? { mediaType: details.mediaType } : {}),
        });
      }
    );

    session.defaultSession.setPermissionRequestHandler(
      (webContents, permission, callback, details) => {
        if (!voicePermissions) {
          callback(false);
          return;
        }
        const mediaTypesRaw = (details as { mediaTypes?: unknown }).mediaTypes;
        const mediaTypes = Array.isArray(mediaTypesRaw)
          ? mediaTypesRaw.filter((item): item is string => typeof item === 'string')
          : undefined;
        const allowed = voicePermissions.evaluatePermissionRequest({
          webContentsId: webContents.id,
          permission,
          requestingUrl: details.requestingUrl,
          isMainFrame: details.isMainFrame,
          ...(mediaTypes !== undefined ? { mediaTypes } : {}),
        });
        callback(allowed);
      }
    );

    session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
      callback({
        responseHeaders: {
          ...details.responseHeaders,
          'Content-Security-Policy': [cspPolicy],
        },
      });
    });

    sidecarSupervisor = new SidecarSupervisor({
      isPackaged: app.isPackaged,
      resourcesPath: process.resourcesPath,
      dataDir: path.join(app.getPath('userData'), 'data'),
      beforeStop: () => {
        voicePermissions?.revokeLease();
        voiceBridge?.cancelAll();
        chatBridge?.cancelAll();
      },
      onStatusChange: (status) => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send(IPC_CHANNELS.SYSTEM_SIDECAR_STATUS_EVENT, status);
        }
      },
    });
    const mainSessionIdentity = createMainSessionIdentity();
    chatBridge = new MainChatBridge(
      () => sidecarSupervisor?.getConnectionConfig() ?? null,
      mainSessionIdentity
    );
    voiceBridge = new MainVoiceBridge(() => sidecarSupervisor?.getConnectionConfig() ?? null);
    memoryBridge = new MainMemoryBridge({
      getConnection: () => sidecarSupervisor?.getConnectionConfig() ?? null,
      sessionIdentity: mainSessionIdentity,
      confirmMemoryAction: async (req) => {
        const actionLabel =
          req.operation === 'create'
            ? 'Save Memory'
            : req.operation === 'update'
              ? 'Update Memory'
              : 'Delete Memory';
        const detailLines = [
          `Operation: ${req.operation.toUpperCase()}`,
          ...(req.memoryId ? [`Memory ID: ${req.memoryId}`] : []),
          ...(req.category ? [`Category: ${req.category}`] : []),
          ...(req.contentPreview ? [`Preview: ${req.contentPreview}`] : []),
        ];
        const msgOpts = {
          type: 'question' as const,
          buttons: ['Approve Once', 'Cancel'],
          defaultId: 1,
          cancelId: 1,
          title: `Saarthi — Confirm ${actionLabel}`,
          message: `Allow Saarthi to ${req.operation} this long-term memory?`,
          detail: detailLines.join('\n'),
          noLink: true,
        };
        const result =
          mainWindow && !mainWindow.isDestroyed()
            ? await dialog.showMessageBox(mainWindow, msgOpts)
            : await dialog.showMessageBox(msgOpts);
        return result.response === 0;
      },
    });

    registerIpcHandlers({
      devOrigin,
      bundledIndexPath,
      preferencesStore,
      getMainWindow: () => mainWindow,
      sidecarSupervisor,
      chatBridge,
      voiceBridge,
      memoryBridge,
      voicePermissions,
    });

    createMainWindow(devOrigin, bundledIndexPath);
    void sidecarSupervisor.start();

    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) {
        createMainWindow(devOrigin, bundledIndexPath);
      }
    });
  });

  app.on('before-quit', (event) => {
    if (shutdownCompleted) {
      return;
    }
    event.preventDefault();
    if (shutdownInProgress) {
      return;
    }
    shutdownInProgress = true;
    voicePermissions?.revokeLease();
    voiceBridge?.cancelAll();
    const stopPromise = sidecarSupervisor ? sidecarSupervisor.stop() : Promise.resolve();
    void stopPromise.finally(() => {
      shutdownCompleted = true;
      app.quit();
    });
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') {
      app.quit();
    }
  });
}
