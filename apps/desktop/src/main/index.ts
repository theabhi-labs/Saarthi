import { app, BrowserWindow, session } from 'electron';
import path from 'node:path';
import { IPC_CHANNELS } from '../shared/contracts';
import { MainChatBridge } from './chatBridge';
import { registerIpcHandlers } from './ipc';
import { PreferencesStore } from './preferences';
import {
  getMainWindowWebPreferences,
  getRendererCspPolicy,
  isAllowedNavigationTarget,
  resolveDevServerUrl,
} from './security';
import { SidecarSupervisor } from './sidecar';

let mainWindow: BrowserWindow | null = null;
let sidecarSupervisor: SidecarSupervisor | null = null;
let chatBridge: MainChatBridge | null = null;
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

  void app.whenReady().then(() => {
    const devOrigin = resolveDevServerUrl(process.env['VITE_DEV_SERVER_URL'], app.isPackaged);
    const bundledIndexPath = path.join(__dirname, '../renderer/index.html');
    const cspPolicy = getRendererCspPolicy(devOrigin);
    const preferencesStore = new PreferencesStore(app.getPath('userData'));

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
      beforeStop: () => {
        chatBridge?.cancelAll();
      },
      onStatusChange: (status) => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send(IPC_CHANNELS.SYSTEM_SIDECAR_STATUS_EVENT, status);
        }
      },
    });
    chatBridge = new MainChatBridge(() => sidecarSupervisor?.getConnectionConfig() ?? null);

    registerIpcHandlers({
      devOrigin,
      bundledIndexPath,
      preferencesStore,
      getMainWindow: () => mainWindow,
      sidecarSupervisor,
      chatBridge,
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
