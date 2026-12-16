import type { WebPreferences } from 'electron';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type {
  ChatStreamRequestPayload,
  ChatTurnInput,
  ReducedMotionMode,
  ThemeMode,
  UiPreferences,
} from '../shared/contracts';

export const RENDERER_CSP_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "frame-ancestors 'none'",
].join('; ');

const ALLOWED_EXTERNAL_HOSTS = new Set<string>(['ai.google.dev', 'github.com']);

const ALLOWED_PREFERENCE_KEYS = new Set<string>([
  'sidebarCollapsed',
  'theme',
  'reducedMotionMode',
  'onboardingCompleted',
  'closeToTray',
]);

/**
 * Enforces Phase 1 zero-trust Renderer security defaults (NFR-010, SEC-05).
 */
export function getMainWindowWebPreferences(preloadPath: string): WebPreferences {
  return {
    preload: preloadPath,
    contextIsolation: true,
    nodeIntegration: false,
    sandbox: true,
    webSecurity: true,
    allowRunningInsecureContent: false,
    experimentalFeatures: false,
  };
}

/**
 * Validates that a dev server URL is only used when unpackaged and strictly loopback HTTP.
 */
export function resolveDevServerUrl(
  rawUrl: string | undefined,
  isPackaged: boolean
): string | null {
  if (isPackaged || !rawUrl) {
    return null;
  }
  try {
    const parsed = new URL(rawUrl);
    const isLoopback = parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost';
    if (parsed.protocol !== 'http:' || !isLoopback) {
      return null;
    }
    return parsed.origin;
  } catch {
    return null;
  }
}

/**
 * Returns the Renderer CSP policy, allowing loopback Vite HMR WebSockets only in dev mode.
 */
export function getRendererCspPolicy(devOrigin: string | null): string {
  if (!devOrigin) {
    return RENDERER_CSP_POLICY;
  }
  const parsed = new URL(devOrigin);
  const wsOrigin = `ws://${parsed.host}`;
  return [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    `connect-src 'self' ${wsOrigin}`,
    "object-src 'none'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
  ].join('; ');
}

/**
 * Strictly validates Renderer navigation targets using exact origin or bundled index.html path.
 */
export function isAllowedNavigationTarget(
  targetUrl: string,
  devOrigin: string | null,
  bundledIndexPath: string
): boolean {
  try {
    const parsed = new URL(targetUrl);
    if (devOrigin !== null) {
      return parsed.origin === devOrigin;
    }
    if (parsed.protocol === 'file:') {
      const targetPath = path.resolve(fileURLToPath(parsed));
      const allowedPath = path.resolve(bundledIndexPath);
      return targetPath.toLowerCase() === allowedPath.toLowerCase();
    }
    return false;
  } catch {
    return false;
  }
}

/**
 * Validates that an IPC sender frame URL matches the approved Saarthi application origin.
 */
export function isTrustedIpcSender(
  senderUrl: string | undefined,
  devOrigin: string | null,
  bundledIndexPath: string
): boolean {
  if (!senderUrl) {
    return false;
  }
  return isAllowedNavigationTarget(senderUrl, devOrigin, bundledIndexPath);
}

/**
 * Validates an external URL against HTTPS-only and explicit host allowlist rules.
 */
export function isAllowedExternalUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return (
      parsed.protocol === 'https:' && ALLOWED_EXTERNAL_HOSTS.has(parsed.hostname.toLowerCase())
    );
  } catch {
    return false;
  }
}

function isThemeMode(value: unknown): value is ThemeMode {
  return value === 'dark' || value === 'light';
}

function isReducedMotionMode(value: unknown): value is ReducedMotionMode {
  return value === 'system' || value === 'always' || value === 'off';
}

/**
 * Strictly validates non-sensitive UI preferences IPC patch payloads (rejects unknown keys/types).
 */
export function validatePreferencesPatch(raw: unknown): Partial<UiPreferences> {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid preferences payload: expected a plain object.');
  }

  const record = raw as Record<string, unknown>;
  const patch: Partial<UiPreferences> = {};

  for (const key of Object.keys(record)) {
    if (!ALLOWED_PREFERENCE_KEYS.has(key)) {
      throw new Error(`Invalid preferences key: "${key}".`);
    }
  }

  if ('sidebarCollapsed' in record) {
    if (typeof record['sidebarCollapsed'] !== 'boolean') {
      throw new Error('Invalid sidebarCollapsed value: expected boolean.');
    }
    patch.sidebarCollapsed = record['sidebarCollapsed'];
  }

  if ('theme' in record) {
    if (!isThemeMode(record['theme'])) {
      throw new Error('Invalid theme value: expected "dark" or "light".');
    }
    patch.theme = record['theme'];
  }

  if ('reducedMotionMode' in record) {
    if (!isReducedMotionMode(record['reducedMotionMode'])) {
      throw new Error('Invalid reducedMotionMode value: expected "system", "always", or "off".');
    }
    patch.reducedMotionMode = record['reducedMotionMode'];
  }

  if ('onboardingCompleted' in record) {
    if (typeof record['onboardingCompleted'] !== 'boolean') {
      throw new Error('Invalid onboardingCompleted value: expected boolean.');
    }
    patch.onboardingCompleted = record['onboardingCompleted'];
  }

  if ('closeToTray' in record) {
    if (typeof record['closeToTray'] !== 'boolean') {
      throw new Error('Invalid closeToTray value: expected boolean.');
    }
    patch.closeToTray = record['closeToTray'];
  }

  return patch;
}

const MAX_IPC_MESSAGE_CHARS = 16000;
const MAX_IPC_HISTORY_TURNS = 40;
const REQUEST_ID_PATTERN = /^[a-zA-Z0-9_-]{4,64}$/;

/**
 * Strictly validates chat stream payloads crossing the IPC boundary.
 * Rejects system roles, oversized inputs, and malformed history arrays.
 */
export function validateChatStreamPayload(raw: unknown): ChatStreamRequestPayload {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid chat payload: expected a plain object.');
  }

  const record = raw as Record<string, unknown>;
  const allowedKeys = new Set(['requestId', 'message', 'history', 'model']);
  for (const key of Object.keys(record)) {
    if (!allowedKeys.has(key)) {
      throw new Error(`Invalid chat payload key: "${key}".`);
    }
  }

  const requestId = record['requestId'];
  if (typeof requestId !== 'string' || !REQUEST_ID_PATTERN.test(requestId)) {
    throw new Error('Invalid chat requestId.');
  }

  const rawMessage = record['message'];
  if (typeof rawMessage !== 'string') {
    throw new Error('Invalid chat message: expected string.');
  }
  const message = rawMessage.trim();
  if (message.length === 0 || message.length > MAX_IPC_MESSAGE_CHARS) {
    throw new Error('Chat message length out of allowed range.');
  }

  const rawHistory = record['history'];
  if (!Array.isArray(rawHistory) || rawHistory.length > MAX_IPC_HISTORY_TURNS) {
    throw new Error('Invalid chat history array.');
  }

  const history: ChatTurnInput[] = [];
  for (const item of rawHistory) {
    if (typeof item !== 'object' || item === null || Array.isArray(item)) {
      throw new Error('Invalid chat history entry.');
    }
    const turn = item as Record<string, unknown>;
    const role = turn['role'];
    const content = turn['content'];
    if (role !== 'user' && role !== 'assistant') {
      throw new Error('Invalid chat history role: only user and assistant are permitted.');
    }
    if (
      typeof content !== 'string' ||
      content.trim().length === 0 ||
      content.length > MAX_IPC_MESSAGE_CHARS
    ) {
      throw new Error('Invalid chat history content.');
    }
    history.push({ role, content: content.trim() });
  }

  const rawModel = record['model'];
  if (
    rawModel !== undefined &&
    (typeof rawModel !== 'string' || rawModel.trim().length === 0 || rawModel.length > 100)
  ) {
    throw new Error('Invalid model identifier.');
  }

  return {
    requestId,
    message,
    history,
    ...(typeof rawModel === 'string' ? { model: rawModel.trim() } : {}),
  };
}

/**
 * Strictly validates a chat cancellation request identifier.
 */
export function validateRequestId(raw: unknown): string {
  if (typeof raw !== 'string' || !REQUEST_ID_PATTERN.test(raw)) {
    throw new Error('Invalid chat requestId.');
  }
  return raw;
}
