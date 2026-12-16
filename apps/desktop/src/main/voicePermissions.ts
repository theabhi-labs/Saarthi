import type { WebContents } from 'electron';
import { isTrustedIpcSender } from './security';

export interface ActivePttLease {
  sessionId: string;
  webContentsId: number;
  expiresAtMs: number;
}

export interface PermissionCheckInput {
  webContentsId: number | null;
  permission: string;
  requestingOrigin: string;
  requestingUrl?: string | undefined;
  isMainFrame?: boolean | undefined;
  mediaType?: string | undefined;
}

export interface PermissionRequestInput {
  webContentsId: number | null;
  permission: string;
  requestingUrl?: string | undefined;
  isMainFrame?: boolean | undefined;
  mediaTypes?: ReadonlyArray<string> | undefined;
}

const DEFAULT_PTT_LEASE_TTL_MS = 60_000;

/**
 * Authoritative Electron Main gate for microphone permissions.
 * Denies by default; grants audio-only 'media' strictly when trusted origin,
 * main frame, PreferencesStore.voiceInputEnabled, and an active WebContents-bound
 * PTT lease all hold simultaneously.
 */
export class VoicePermissionManager {
  private readonly devOrigin: string | null;
  private readonly bundledIndexPath: string;
  private readonly isVoiceInputEnabled: () => boolean;
  private readonly leaseTtlMs: number;
  private readonly nowMs: () => number;

  private activeLease: ActivePttLease | null = null;
  private readonly boundDestroyedListeners = new Set<number>();

  public constructor(options: {
    devOrigin: string | null;
    bundledIndexPath: string;
    isVoiceInputEnabled: () => boolean;
    leaseTtlMs?: number;
    nowMs?: () => number;
  }) {
    this.devOrigin = options.devOrigin;
    this.bundledIndexPath = options.bundledIndexPath;
    this.isVoiceInputEnabled = options.isVoiceInputEnabled;
    this.leaseTtlMs = options.leaseTtlMs ?? DEFAULT_PTT_LEASE_TTL_MS;
    this.nowMs = options.nowMs ?? (() => Date.now());
  }

  public authorizePtt(
    sessionId: string,
    webContents: Pick<WebContents, 'id' | 'once' | 'isDestroyed'>
  ): { authorized: boolean; reason?: string } {
    if (webContents.isDestroyed()) {
      return { authorized: false, reason: 'Requesting window is destroyed.' };
    }
    if (!this.isVoiceInputEnabled()) {
      this.revokeLease();
      return {
        authorized: false,
        reason: 'Voice input is disabled in Saarthi Settings.',
      };
    }

    if (!this.boundDestroyedListeners.has(webContents.id)) {
      this.boundDestroyedListeners.add(webContents.id);
      webContents.once('destroyed', () => {
        this.boundDestroyedListeners.delete(webContents.id);
        this.revokeForWebContents(webContents.id);
      });
    }

    this.activeLease = {
      sessionId,
      webContentsId: webContents.id,
      expiresAtMs: this.nowMs() + this.leaseTtlMs,
    };
    return { authorized: true };
  }

  public revokeLease(sessionId?: string): void {
    if (!this.activeLease) {
      return;
    }
    if (sessionId === undefined || this.activeLease.sessionId === sessionId) {
      this.activeLease = null;
    }
  }

  public revokeForWebContents(webContentsId: number): void {
    if (this.activeLease?.webContentsId === webContentsId) {
      this.activeLease = null;
    }
  }

  public getActiveLease(): ActivePttLease | null {
    if (!this.activeLease) {
      return null;
    }
    if (this.nowMs() > this.activeLease.expiresAtMs) {
      this.activeLease = null;
      return null;
    }
    return { ...this.activeLease };
  }

  public evaluatePermissionCheck(input: PermissionCheckInput): boolean {
    if (input.permission !== 'media') {
      return false;
    }
    if (input.isMainFrame !== true) {
      return false;
    }
    if (input.mediaType !== 'audio') {
      return false;
    }
    const originCandidate =
      input.requestingUrl && input.requestingUrl.length > 0
        ? input.requestingUrl
        : input.requestingOrigin;
    if (!isTrustedIpcSender(originCandidate, this.devOrigin, this.bundledIndexPath)) {
      return false;
    }
    if (!this.isVoiceInputEnabled()) {
      return false;
    }
    const lease = this.getActiveLease();
    return (
      lease !== null && input.webContentsId !== null && lease.webContentsId === input.webContentsId
    );
  }

  public evaluatePermissionRequest(input: PermissionRequestInput): boolean {
    if (input.permission !== 'media') {
      return false;
    }
    if (input.isMainFrame !== true) {
      return false;
    }
    if (
      !Array.isArray(input.mediaTypes) ||
      input.mediaTypes.length !== 1 ||
      input.mediaTypes[0] !== 'audio'
    ) {
      return false;
    }
    if (!isTrustedIpcSender(input.requestingUrl, this.devOrigin, this.bundledIndexPath)) {
      return false;
    }
    if (!this.isVoiceInputEnabled()) {
      return false;
    }
    const lease = this.getActiveLease();
    return (
      lease !== null && input.webContentsId !== null && lease.webContentsId === input.webContentsId
    );
  }
}
