import crypto from 'node:crypto';

const MAIN_SESSION_ID_RE = /^[A-Za-z0-9_-]{8,128}$/;

/**
 * Single Electron Main-owned authoritative session identity shared across Main bridges
 * (MainChatBridge and MainMemoryBridge). Never exposed to Preload or Renderer.
 */
export interface MainSessionIdentity {
  readonly sessionId: string;
}

export function assertValidMainSessionId(raw: string): string {
  const trimmed = raw.trim();
  if (!MAIN_SESSION_ID_RE.test(trimmed)) {
    throw new Error('Invalid Electron Main session identity format.');
  }
  return trimmed;
}

export function createMainSessionIdentity(explicitSessionId?: string): MainSessionIdentity {
  if (explicitSessionId !== undefined) {
    return Object.freeze({ sessionId: assertValidMainSessionId(explicitSessionId) });
  }
  return Object.freeze({
    sessionId: `main_${crypto.randomBytes(16).toString('hex')}`,
  });
}
