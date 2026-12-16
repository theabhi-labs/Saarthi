import type { VoiceSessionState } from '@shared/contracts';
import type { VoiceVisualState } from '@renderer/types/ui';

export const VALID_VOICE_TRANSITIONS: Record<VoiceSessionState, ReadonlySet<VoiceSessionState>> = {
  IDLE: new Set(['REQUESTING_PERMISSION', 'PROCESSING', 'SPEAKING', 'ERROR']),
  REQUESTING_PERMISSION: new Set(['LISTENING', 'INTERRUPTED', 'ERROR', 'IDLE']),
  LISTENING: new Set(['STOPPING_RECORDING', 'INTERRUPTED', 'ERROR', 'IDLE']),
  STOPPING_RECORDING: new Set(['TRANSCRIBING', 'INTERRUPTED', 'ERROR', 'IDLE']),
  TRANSCRIBING: new Set(['AWAITING_CONFIRMATION', 'PROCESSING', 'INTERRUPTED', 'ERROR', 'IDLE']),
  AWAITING_CONFIRMATION: new Set(['PROCESSING', 'INTERRUPTED', 'IDLE', 'REQUESTING_PERMISSION']),
  PROCESSING: new Set(['SPEAKING', 'INTERRUPTED', 'ERROR', 'IDLE']),
  SPEAKING: new Set(['INTERRUPTED', 'ERROR', 'IDLE']),
  INTERRUPTED: new Set(['IDLE', 'REQUESTING_PERMISSION']),
  ERROR: new Set(['IDLE', 'REQUESTING_PERMISSION']),
};

export function canTransitionVoiceState(from: VoiceSessionState, to: VoiceSessionState): boolean {
  if (from === to) {
    return false;
  }
  return VALID_VOICE_TRANSITIONS[from].has(to);
}

export function assertVoiceTransition(
  from: VoiceSessionState,
  to: VoiceSessionState
): VoiceSessionState {
  if (!canTransitionVoiceState(from, to)) {
    throw new Error(`Invalid voice state transition: ${from} -> ${to}`);
  }
  return to;
}

export function isVoiceBusyState(state: VoiceSessionState): boolean {
  return (
    state === 'REQUESTING_PERMISSION' ||
    state === 'LISTENING' ||
    state === 'STOPPING_RECORDING' ||
    state === 'TRANSCRIBING' ||
    state === 'PROCESSING' ||
    state === 'SPEAKING'
  );
}

export function createVoiceSessionId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `voice_${crypto.randomUUID().replace(/-/g, '').slice(0, 16)}`;
  }
  return `voice_${String(Date.now())}_${String(Math.random()).slice(2, 8)}`;
}

export function toOrbVisualState(state: VoiceSessionState): VoiceVisualState {
  switch (state) {
    case 'IDLE':
      return 'idle';
    case 'REQUESTING_PERMISSION':
    case 'LISTENING':
      return 'listening';
    case 'STOPPING_RECORDING':
    case 'TRANSCRIBING':
    case 'AWAITING_CONFIRMATION':
    case 'PROCESSING':
      return 'processing';
    case 'SPEAKING':
      return 'speaking';
    case 'INTERRUPTED':
      return 'interrupted';
    case 'ERROR':
      return 'error';
  }
}

export function formatVoiceStateLabel(state: VoiceSessionState): string {
  switch (state) {
    case 'IDLE':
      return 'Idle';
    case 'REQUESTING_PERMISSION':
      return 'Requesting Permission';
    case 'LISTENING':
      return 'Listening';
    case 'STOPPING_RECORDING':
      return 'Stopping Recording';
    case 'TRANSCRIBING':
      return 'Transcribing';
    case 'AWAITING_CONFIRMATION':
      return 'Awaiting Confirmation';
    case 'PROCESSING':
      return 'Processing';
    case 'SPEAKING':
      return 'Speaking';
    case 'INTERRUPTED':
      return 'Interrupted';
    case 'ERROR':
      return 'Error';
  }
}
