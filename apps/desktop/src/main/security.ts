import type { WebPreferences } from 'electron';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type {
  ChatStreamRequestPayload,
  ChatTurnInput,
  MemoryCreateInput,
  MemoryDeleteInput,
  MemoryListInput,
  MemoryProposalApproveInput,
  MemorySearchInput,
  MemoryStatus,
  MemoryUpdateInput,
  ReducedMotionMode,
  ThemeMode,
  UiPreferences,
  VoiceCaptureIntentPayload,
  VoiceLanguage,
  VoiceSynthesizePayload,
  VoiceTranscribePayload,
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
  'voiceInputEnabled',
  'voiceOutputEnabled',
  'voiceLanguage',
  'voiceId',
  'voiceSpeed',
  'autoSendVoiceTranscript',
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

  if ('voiceInputEnabled' in record) {
    if (typeof record['voiceInputEnabled'] !== 'boolean') {
      throw new Error('Invalid voiceInputEnabled value: expected boolean.');
    }
    patch.voiceInputEnabled = record['voiceInputEnabled'];
  }

  if ('voiceOutputEnabled' in record) {
    if (typeof record['voiceOutputEnabled'] !== 'boolean') {
      throw new Error('Invalid voiceOutputEnabled value: expected boolean.');
    }
    patch.voiceOutputEnabled = record['voiceOutputEnabled'];
  }

  if ('voiceLanguage' in record) {
    const lang = record['voiceLanguage'];
    if (lang !== 'auto' && lang !== 'hi' && lang !== 'en') {
      throw new Error('Invalid voiceLanguage: expected "auto", "hi", or "en".');
    }
    patch.voiceLanguage = lang;
  }

  if ('voiceId' in record) {
    const vId = record['voiceId'];
    if (vId !== null && (typeof vId !== 'string' || vId.length === 0 || vId.length > 256)) {
      throw new Error('Invalid voiceId value.');
    }
    patch.voiceId = vId;
  }

  if ('voiceSpeed' in record) {
    const speed = record['voiceSpeed'];
    if (typeof speed !== 'number' || !Number.isFinite(speed) || speed < 0.5 || speed > 2.0) {
      throw new Error('Invalid voiceSpeed: expected finite number between 0.5 and 2.0.');
    }
    patch.voiceSpeed = Math.round(speed * 100) / 100;
  }

  if ('autoSendVoiceTranscript' in record) {
    if (typeof record['autoSendVoiceTranscript'] !== 'boolean') {
      throw new Error('Invalid autoSendVoiceTranscript value: expected boolean.');
    }
    patch.autoSendVoiceTranscript = record['autoSendVoiceTranscript'];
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

const MAX_WAV_BYTES = 2_097_152; // 2 MiB
const MAX_WAV_B64_CHARS = 2_850_000;
const MAX_AUDIO_DURATION_MS = 45_000;
const MIN_AUDIO_DURATION_MS = 100;
const WAV_DURATION_TOLERANCE_MS = 500;

function isVoiceLanguage(raw: unknown): raw is VoiceLanguage {
  return raw === 'auto' || raw === 'hi' || raw === 'en';
}

export function validateVoiceCaptureIntentPayload(raw: unknown): VoiceCaptureIntentPayload {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid voice capture intent payload.');
  }
  const record = raw as Record<string, unknown>;
  const allowedKeys = new Set(['sessionId', 'active']);
  for (const key of Object.keys(record)) {
    if (!allowedKeys.has(key)) {
      throw new Error(`Invalid voice intent key: "${key}".`);
    }
  }
  const sessionId = record['sessionId'];
  if (typeof sessionId !== 'string' || !REQUEST_ID_PATTERN.test(sessionId)) {
    throw new Error('Invalid voice sessionId.');
  }
  if (typeof record['active'] !== 'boolean') {
    throw new Error('Invalid active flag in voice capture intent.');
  }
  return { sessionId, active: record['active'] };
}

/**
 * Validates voice transcription IPC payload including full RIFF/WAVE header,
 * 16 kHz mono 16-bit PCM format, 2 MB / 45s bounds, and duration consistency.
 */
export function validateVoiceTranscribePayload(raw: unknown): VoiceTranscribePayload {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid voice transcribe payload: expected plain object.');
  }
  const record = raw as Record<string, unknown>;
  const allowedKeys = new Set(['sessionId', 'audioBase64', 'mimeType', 'durationMs', 'language']);
  for (const key of Object.keys(record)) {
    if (!allowedKeys.has(key)) {
      throw new Error(`Invalid voice transcribe key: "${key}".`);
    }
  }

  const sessionId = record['sessionId'];
  if (typeof sessionId !== 'string' || !REQUEST_ID_PATTERN.test(sessionId)) {
    throw new Error('Invalid voice sessionId.');
  }
  if (record['mimeType'] !== 'audio/wav') {
    throw new Error('Unsupported voice mimeType: only audio/wav is accepted.');
  }
  const durationMs = record['durationMs'];
  if (
    typeof durationMs !== 'number' ||
    !Number.isInteger(durationMs) ||
    durationMs < MIN_AUDIO_DURATION_MS ||
    durationMs > MAX_AUDIO_DURATION_MS
  ) {
    throw new Error('Voice durationMs out of permitted 100ms..45000ms bounds.');
  }

  const language = record['language'];
  if (!isVoiceLanguage(language)) {
    throw new Error('Invalid voice language: expected "auto", "hi", or "en".');
  }

  const audioBase64 = record['audioBase64'];
  if (
    typeof audioBase64 !== 'string' ||
    audioBase64.length < 60 ||
    audioBase64.length > MAX_WAV_B64_CHARS ||
    !/^[A-Za-z0-9+/]+={0,2}$/.test(audioBase64)
  ) {
    throw new Error('Invalid or oversized base64 WAV audio payload.');
  }

  const buf = Buffer.from(audioBase64, 'base64');
  if (buf.length < 44 || buf.length > MAX_WAV_BYTES) {
    throw new Error('Decoded WAV audio exceeds 2 MB cap or is smaller than 44 bytes.');
  }
  if (buf.toString('ascii', 0, 4) !== 'RIFF' || buf.toString('ascii', 8, 12) !== 'WAVE') {
    throw new Error('Malformed WAV audio: missing RIFF/WAVE header.');
  }

  const riffSize = buf.readUInt32LE(4);
  if (riffSize + 8 > buf.length) {
    throw new Error('Malformed WAV audio: RIFF size exceeds payload.');
  }

  let offset = 12;
  let fmtFound = false;
  let dataSize: number | null = null;
  let audioFormat = 0;
  let channels = 0;
  let sampleRate = 0;
  let bitsPerSample = 0;

  while (offset + 8 <= buf.length) {
    const chunkId = buf.toString('ascii', offset, offset + 4);
    const chunkSize = buf.readUInt32LE(offset + 4);
    const dataStart = offset + 8;
    const dataEnd = dataStart + chunkSize;
    if (dataEnd > buf.length) {
      throw new Error('Malformed WAV audio: subchunk extends past buffer.');
    }
    if (chunkId === 'fmt ') {
      if (chunkSize < 16) {
        throw new Error('Malformed WAV fmt subchunk.');
      }
      audioFormat = buf.readUInt16LE(dataStart);
      channels = buf.readUInt16LE(dataStart + 2);
      sampleRate = buf.readUInt32LE(dataStart + 4);
      bitsPerSample = buf.readUInt16LE(dataStart + 14);
      fmtFound = true;
    } else if (chunkId === 'data') {
      dataSize = chunkSize;
      break;
    }
    offset = dataEnd + (chunkSize % 2);
  }

  if (!fmtFound || dataSize === null || dataSize === 0) {
    throw new Error('Malformed WAV audio: missing fmt or non-empty data chunk.');
  }
  if (audioFormat !== 1 || channels !== 1 || sampleRate !== 16000 || bitsPerSample !== 16) {
    throw new Error('Unsupported WAV format: strictly requires 16000 Hz mono 16-bit PCM.');
  }

  const computedMs = Math.round(dataSize / 32);
  if (computedMs < MIN_AUDIO_DURATION_MS || computedMs > MAX_AUDIO_DURATION_MS) {
    throw new Error('WAV PCM duration out of permitted 100ms..45000ms bounds.');
  }
  if (Math.abs(computedMs - durationMs) > WAV_DURATION_TOLERANCE_MS) {
    throw new Error('WAV duration metadata does not match encoded PCM byte length.');
  }

  return {
    sessionId,
    audioBase64,
    mimeType: 'audio/wav',
    durationMs,
    language,
  };
}

export function validateVoiceSynthesizePayload(raw: unknown): VoiceSynthesizePayload {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid voice synthesize payload.');
  }
  const record = raw as Record<string, unknown>;
  const allowedKeys = new Set(['sessionId', 'text', 'voiceId', 'languageHint', 'speed']);
  for (const key of Object.keys(record)) {
    if (!allowedKeys.has(key)) {
      throw new Error(`Invalid voice synthesize key: "${key}".`);
    }
  }
  const sessionId = record['sessionId'];
  if (typeof sessionId !== 'string' || !REQUEST_ID_PATTERN.test(sessionId)) {
    throw new Error('Invalid voice sessionId.');
  }
  const rawText = record['text'];
  if (typeof rawText !== 'string' || rawText.trim().length === 0 || rawText.trim().length > 300) {
    throw new Error('Voice synthesize text must be 1..300 characters.');
  }
  const voiceId = record['voiceId'];
  if (
    voiceId !== undefined &&
    voiceId !== null &&
    (typeof voiceId !== 'string' || voiceId.length === 0 || voiceId.length > 256)
  ) {
    throw new Error('Invalid voiceId in synthesis request.');
  }
  const languageHint = record['languageHint'];
  if (!isVoiceLanguage(languageHint)) {
    throw new Error('Invalid languageHint: expected "auto", "hi", or "en".');
  }
  const speed = record['speed'];
  if (typeof speed !== 'number' || !Number.isFinite(speed) || speed < 0.5 || speed > 2.0) {
    throw new Error('Invalid speech speed: expected 0.5..2.0.');
  }
  return {
    sessionId,
    text: rawText.trim(),
    ...(voiceId !== undefined ? { voiceId } : {}),
    languageHint,
    speed,
  };
}

/**
 * Validates Main-owned SAARTHI_DATA_DIR strictly before passing it to Python.
 * Rejects relative paths, null bytes, traversal segments ('..'), OS system folders, and symlinks.
 */
export function validateAndResolveDataDir(rawDir: string): string {
  const trimmed = rawDir.trim();
  if (!trimmed || trimmed.includes('\0')) {
    throw new Error('SAARTHI_DATA_DIR must be a non-empty valid path.');
  }
  const normalizedSegments = trimmed.replace(/\//g, '\\').split('\\').filter(Boolean);
  if (normalizedSegments.includes('..')) {
    throw new Error('SAARTHI_DATA_DIR must not contain path traversal segments.');
  }
  if (!path.isAbsolute(trimmed)) {
    throw new Error('SAARTHI_DATA_DIR must be an absolute directory path.');
  }
  const parsedRoot = path.parse(path.resolve(trimmed)).root;
  if (path.resolve(trimmed).toLowerCase() === parsedRoot.toLowerCase()) {
    throw new Error('SAARTHI_DATA_DIR cannot be a filesystem root directory.');
  }
  const lower = path.resolve(trimmed).toLowerCase();
  if (
    (lower.includes('\\windows') ||
      lower.includes('\\program files') ||
      lower.includes('\\programdata')) &&
    !lower.includes('temp')
  ) {
    throw new Error('SAARTHI_DATA_DIR cannot target a protected Windows system directory.');
  }
  if (fs.existsSync(trimmed)) {
    const stat = fs.lstatSync(trimmed);
    if (stat.isSymbolicLink() || !stat.isDirectory()) {
      throw new Error('SAARTHI_DATA_DIR must reference a real directory, not a symlink or file.');
    }
    const resolvedInput = path.resolve(trimmed);
    const realTarget = fs.realpathSync(trimmed);
    if (resolvedInput.toLowerCase() !== realTarget.toLowerCase()) {
      throw new Error('SAARTHI_DATA_DIR path must not traverse Windows junctions or symlinks.');
    }
  } else {
    fs.mkdirSync(trimmed, { recursive: true });
  }
  return fs.realpathSync(trimmed);
}

const MEMORY_ID_PATTERN = /^[A-Za-z0-9_-]{4,64}$/;

export function validateMemoryId(raw: unknown): string {
  if (typeof raw !== 'string' || !MEMORY_ID_PATTERN.test(raw.trim())) {
    throw new Error('Malformed memoryId in IPC payload.');
  }
  return raw.trim();
}

export function validateMemoryCreatePayload(raw: unknown): MemoryCreateInput {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid memory create payload.');
  }
  const record = raw as Record<string, unknown>;
  const allowedKeys = new Set([
    'category',
    'content',
    'entities',
    'sourceConversationId',
    'sourceMessageId',
    'isPinned',
    'confidence',
    'expiresAt',
    'sensitiveConsentAcknowledged',
  ]);
  for (const key of Object.keys(record)) {
    if (!allowedKeys.has(key)) {
      throw new Error(`Disallowed memory create key: "${key}".`);
    }
  }
  const category = record['category'];
  const content = record['content'];
  if (typeof category !== 'string' || category.trim().length === 0 || category.length > 32) {
    throw new Error('Invalid memory category.');
  }
  if (typeof content !== 'string' || content.trim().length === 0 || content.length > 600) {
    throw new Error('Memory content must be 1..600 characters.');
  }

  let entities: string[] | undefined;
  if ('entities' in record && record['entities'] !== undefined) {
    if (!Array.isArray(record['entities']) || record['entities'].length > 12) {
      throw new Error('Invalid memory entities list.');
    }
    entities = record['entities'].map((item) => {
      if (typeof item !== 'string') {
        throw new Error('Memory entity must be a string.');
      }
      return item;
    });
  }

  const sourceConversationId = record['sourceConversationId'];
  if (
    sourceConversationId !== undefined &&
    sourceConversationId !== null &&
    (typeof sourceConversationId !== 'string' || !MEMORY_ID_PATTERN.test(sourceConversationId))
  ) {
    throw new Error('Invalid sourceConversationId.');
  }

  const sourceMessageId = record['sourceMessageId'];
  if (
    sourceMessageId !== undefined &&
    sourceMessageId !== null &&
    (typeof sourceMessageId !== 'string' || !MEMORY_ID_PATTERN.test(sourceMessageId))
  ) {
    throw new Error('Invalid sourceMessageId.');
  }

  const isPinned = record['isPinned'];
  if (isPinned !== undefined && typeof isPinned !== 'boolean') {
    throw new Error('Invalid isPinned value.');
  }

  const confidence = record['confidence'];
  if (
    confidence !== undefined &&
    (typeof confidence !== 'number' ||
      !Number.isFinite(confidence) ||
      confidence < 0 ||
      confidence > 1)
  ) {
    throw new Error('Invalid confidence value.');
  }

  const expiresAt = record['expiresAt'];
  if (
    expiresAt !== undefined &&
    expiresAt !== null &&
    (typeof expiresAt !== 'string' || expiresAt.length > 64)
  ) {
    throw new Error('Invalid expiresAt value.');
  }

  const sensitiveConsentAcknowledged = record['sensitiveConsentAcknowledged'];
  if (
    sensitiveConsentAcknowledged !== undefined &&
    typeof sensitiveConsentAcknowledged !== 'boolean'
  ) {
    throw new Error('Invalid sensitiveConsentAcknowledged value.');
  }

  return {
    category: category.trim(),
    content,
    ...(entities !== undefined ? { entities } : {}),
    ...(sourceConversationId !== undefined ? { sourceConversationId } : {}),
    ...(sourceMessageId !== undefined ? { sourceMessageId } : {}),
    ...(isPinned !== undefined ? { isPinned } : {}),
    ...(confidence !== undefined ? { confidence } : {}),
    ...(expiresAt !== undefined ? { expiresAt } : {}),
    ...(sensitiveConsentAcknowledged !== undefined ? { sensitiveConsentAcknowledged } : {}),
  };
}

export function validateMemoryUpdatePayload(raw: unknown): MemoryUpdateInput {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid memory update payload.');
  }
  const record = raw as Record<string, unknown>;
  const allowedKeys = new Set([
    'memoryId',
    'category',
    'content',
    'entities',
    'isPinned',
    'status',
    'expiresAt',
    'clearExpiresAt',
    'sensitiveConsentAcknowledged',
  ]);
  for (const key of Object.keys(record)) {
    if (!allowedKeys.has(key)) {
      throw new Error(`Disallowed memory update key: "${key}".`);
    }
  }
  const memoryId = validateMemoryId(record['memoryId']);
  const category = record['category'];
  if (
    category !== undefined &&
    (typeof category !== 'string' || category.trim().length === 0 || category.length > 32)
  ) {
    throw new Error('Invalid category in memory update.');
  }
  const content = record['content'];
  if (
    content !== undefined &&
    (typeof content !== 'string' || content.trim().length === 0 || content.length > 600)
  ) {
    throw new Error('Invalid content in memory update.');
  }
  let entities: string[] | undefined;
  if ('entities' in record && record['entities'] !== undefined) {
    if (!Array.isArray(record['entities']) || record['entities'].length > 12) {
      throw new Error('Invalid entities in memory update.');
    }
    entities = record['entities'].map((item) => {
      if (typeof item !== 'string') {
        throw new Error('Memory entity must be a string.');
      }
      return item;
    });
  }
  const isPinned = record['isPinned'];
  if (isPinned !== undefined && typeof isPinned !== 'boolean') {
    throw new Error('Invalid isPinned in memory update.');
  }
  const status = record['status'];
  if (status !== undefined && status !== 'active' && status !== 'superseded') {
    throw new Error('Invalid status in memory update.');
  }
  const expiresAt = record['expiresAt'];
  if (
    expiresAt !== undefined &&
    expiresAt !== null &&
    (typeof expiresAt !== 'string' || expiresAt.length > 64)
  ) {
    throw new Error('Invalid expiresAt in memory update.');
  }
  const clearExpiresAt = record['clearExpiresAt'];
  if (clearExpiresAt !== undefined && typeof clearExpiresAt !== 'boolean') {
    throw new Error('Invalid clearExpiresAt in memory update.');
  }
  const sensitiveConsentAcknowledged = record['sensitiveConsentAcknowledged'];
  if (
    sensitiveConsentAcknowledged !== undefined &&
    typeof sensitiveConsentAcknowledged !== 'boolean'
  ) {
    throw new Error('Invalid sensitiveConsentAcknowledged in memory update.');
  }

  return {
    memoryId,
    ...(category !== undefined ? { category: category.trim() } : {}),
    ...(content !== undefined ? { content } : {}),
    ...(entities !== undefined ? { entities } : {}),
    ...(isPinned !== undefined ? { isPinned } : {}),
    ...(status !== undefined ? { status } : {}),
    ...(expiresAt !== undefined ? { expiresAt } : {}),
    ...(clearExpiresAt !== undefined ? { clearExpiresAt } : {}),
    ...(sensitiveConsentAcknowledged !== undefined ? { sensitiveConsentAcknowledged } : {}),
  };
}

export function validateMemoryDeletePayload(raw: unknown): MemoryDeleteInput {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid memory delete payload.');
  }
  const record = raw as Record<string, unknown>;
  for (const key of Object.keys(record)) {
    if (key !== 'memoryId') {
      throw new Error(`Disallowed memory delete key: "${key}".`);
    }
  }
  return { memoryId: validateMemoryId(record['memoryId']) };
}

function isMemoryStatus(val: unknown): val is MemoryStatus {
  return val === 'pending' || val === 'active' || val === 'superseded';
}

export function validateMemoryListPayload(raw: unknown): MemoryListInput {
  if (raw === undefined) {
    return {};
  }
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid memory list payload.');
  }
  const record = raw as Record<string, unknown>;
  for (const key of Object.keys(record)) {
    if (!new Set(['category', 'status', 'page', 'pageSize']).has(key)) {
      throw new Error(`Disallowed memory list key: "${key}".`);
    }
  }
  const category = record['category'];
  if (
    category !== undefined &&
    category !== null &&
    (typeof category !== 'string' || category.length > 32)
  ) {
    throw new Error('Invalid category in memory list.');
  }
  const status = record['status'];
  if (status !== undefined && status !== null && !isMemoryStatus(status)) {
    throw new Error('Invalid status in memory list.');
  }
  const page = record['page'];
  if (
    page !== undefined &&
    (typeof page !== 'number' || !Number.isInteger(page) || page < 1 || page > 10000)
  ) {
    throw new Error('Invalid page in memory list.');
  }
  const pageSize = record['pageSize'];
  if (
    pageSize !== undefined &&
    (typeof pageSize !== 'number' || !Number.isInteger(pageSize) || pageSize < 1 || pageSize > 100)
  ) {
    throw new Error('Invalid pageSize in memory list.');
  }
  return {
    ...(category !== undefined ? { category } : {}),
    ...(status !== undefined ? { status } : {}),
    ...(page !== undefined ? { page } : {}),
    ...(pageSize !== undefined ? { pageSize } : {}),
  };
}

export function validateMemorySearchPayload(raw: unknown): MemorySearchInput {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid memory search payload.');
  }
  const record = raw as Record<string, unknown>;
  for (const key of Object.keys(record)) {
    if (!new Set(['query', 'category', 'status', 'limit']).has(key)) {
      throw new Error(`Disallowed memory search key: "${key}".`);
    }
  }
  const query = record['query'];
  if (typeof query !== 'string' || query.trim().length === 0 || query.length > 256) {
    throw new Error('Search query must be 1..256 characters.');
  }
  const category = record['category'];
  if (
    category !== undefined &&
    category !== null &&
    (typeof category !== 'string' || category.length > 32)
  ) {
    throw new Error('Invalid category in memory search.');
  }
  const status = record['status'];
  if (status !== undefined && status !== null && !isMemoryStatus(status)) {
    throw new Error('Invalid status in memory search.');
  }
  const limit = record['limit'];
  if (
    limit !== undefined &&
    (typeof limit !== 'number' || !Number.isInteger(limit) || limit < 1 || limit > 25)
  ) {
    throw new Error('Invalid limit in memory search.');
  }
  return {
    query: query.trim(),
    ...(category !== undefined ? { category } : {}),
    ...(status !== undefined ? { status } : {}),
    ...(limit !== undefined ? { limit } : {}),
  };
}

export function validateMemoryProposalApprovePayload(raw: unknown): MemoryProposalApproveInput {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new Error('Invalid proposal approve payload.');
  }
  const record = raw as Record<string, unknown>;
  const allowedKeys = new Set([
    'proposalId',
    'category',
    'content',
    'entities',
    'isPinned',
    'expiresAt',
  ]);
  for (const key of Object.keys(record)) {
    if (!allowedKeys.has(key)) {
      throw new Error(`Disallowed proposal approve key: "${key}".`);
    }
  }
  const proposalId = validateMemoryId(record['proposalId']);
  const category = record['category'];
  if (
    category !== undefined &&
    (typeof category !== 'string' || category.trim().length === 0 || category.length > 32)
  ) {
    throw new Error('Invalid category in proposal approval.');
  }
  const content = record['content'];
  if (
    content !== undefined &&
    (typeof content !== 'string' || content.trim().length === 0 || content.length > 600)
  ) {
    throw new Error('Invalid content in proposal approval.');
  }
  let entities: string[] | undefined;
  if ('entities' in record && record['entities'] !== undefined) {
    if (!Array.isArray(record['entities']) || record['entities'].length > 12) {
      throw new Error('Invalid entities in proposal approval.');
    }
    entities = record['entities'].map((item) => {
      if (typeof item !== 'string') {
        throw new Error('Memory entity must be a string.');
      }
      return item;
    });
  }
  const isPinned = record['isPinned'];
  if (isPinned !== undefined && typeof isPinned !== 'boolean') {
    throw new Error('Invalid isPinned in proposal approval.');
  }
  const expiresAt = record['expiresAt'];
  if (
    expiresAt !== undefined &&
    expiresAt !== null &&
    (typeof expiresAt !== 'string' || expiresAt.length > 64)
  ) {
    throw new Error('Invalid expiresAt in proposal approval.');
  }

  return {
    proposalId,
    ...(category !== undefined ? { category: category.trim() } : {}),
    ...(content !== undefined ? { content } : {}),
    ...(entities !== undefined ? { entities } : {}),
    ...(isPinned !== undefined ? { isPinned } : {}),
    ...(expiresAt !== undefined ? { expiresAt } : {}),
  };
}
