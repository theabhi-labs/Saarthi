import { create } from 'zustand';
import type { VoiceCatalogPayload, VoiceSessionState } from '@shared/contracts';
import { desktopBridge } from '@renderer/services/desktopBridge';
import { useAppStore } from '@renderer/stores/useAppStore';
import {
  subscribeToChatStream,
  useChatStore,
  type ChatStreamLifecycleEvent,
} from '@renderer/stores/useChatStore';
import { PttAudioRecorder } from '@renderer/voice/audioCapture';
import { VoiceAudioPlayer } from '@renderer/voice/audioPlayback';
import { extractCompletedSpeechChunks } from '@renderer/voice/speechSanitizer';
import {
  canTransitionVoiceState,
  createVoiceSessionId,
  isVoiceBusyState,
  toOrbVisualState,
} from '@renderer/voice/voiceStateMachine';

export type MicPermissionStatus = 'unknown' | 'granted' | 'denied' | 'unavailable';

interface VoiceStoreState {
  sessionState: VoiceSessionState;
  activeSessionId: string | null;
  micLevel: number;
  pendingTranscript: string | null;
  transcriptLanguage: string | null;
  voiceCatalog: VoiceCatalogPayload | null;
  isLoadingVoices: boolean;
  micPermissionStatus: MicPermissionStatus;
  voiceError: string | null;
  ttsNotice: string | null;

  initializeVoiceIntegration: () => void;
  refreshVoices: () => Promise<void>;
  startPushToTalk: () => Promise<void>;
  stopPushToTalk: () => Promise<void>;
  confirmTranscript: (editedText: string) => Promise<void>;
  discardTranscript: () => void;
  cancelVoice: () => Promise<void>;
  testVoicePlayback: () => Promise<void>;
  dismissVoiceError: () => void;
  resetToIdle: () => void;
}

let recorderInstance: PttAudioRecorder | null = null;
let playerInstance: VoiceAudioPlayer | null = null;
let streamUnsubscribe: (() => void) | null = null;

// Serialized streaming TTS queue state scoped cleanly per message & generation
let activeTtsSessionId: string | null = null;
let activeTtsMessageId: string | null = null;
let ttsTextBuffer = '';
let ttsSawDeltas = false;
const ttsChunkQueue: string[] = [];
let ttsDrainActive = false;
const spokenMessageIds = new Set<string>();

function getPlayer(): VoiceAudioPlayer {
  if (!playerInstance) {
    playerInstance = new VoiceAudioPlayer();
  }
  return playerInstance;
}

export function setVoiceDependenciesForTesting(deps: {
  recorder?: PttAudioRecorder | null;
  player?: VoiceAudioPlayer | null;
}): void {
  if (deps.recorder !== undefined) {
    recorderInstance = deps.recorder;
  }
  if (deps.player !== undefined) {
    playerInstance = deps.player;
  }
}

export const useVoiceStore = create<VoiceStoreState>((set, get) => {
  const applyState = (next: VoiceSessionState): void => {
    set({ sessionState: next });
    useAppStore.getState().setVoiceVisualState(toOrbVisualState(next));
  };

  const resetTtsQueueState = (clearVoiceNotice = false): void => {
    ttsChunkQueue.length = 0;
    ttsTextBuffer = '';
    ttsSawDeltas = false;
    activeTtsMessageId = null;
    if (clearVoiceNotice) {
      set({ ttsNotice: null });
    }
  };

  const drainSpeechQueue = async (sessionId: string, generation: number): Promise<void> => {
    if (ttsDrainActive) {
      return;
    }
    ttsDrainActive = true;
    const player = getPlayer();

    try {
      while (ttsChunkQueue.length > 0) {
        if (player.getGeneration() !== generation || activeTtsSessionId !== sessionId) {
          return;
        }
        const chunk = ttsChunkQueue.shift();
        if (!chunk) {
          continue;
        }
        if (get().sessionState !== 'SPEAKING') {
          if (canTransitionVoiceState(get().sessionState, 'SPEAKING')) {
            applyState('SPEAKING');
          } else {
            set({ sessionState: 'SPEAKING' });
            useAppStore.getState().setVoiceVisualState('speaking');
          }
        }

        const prefs = useAppStore.getState().preferences;
        const result = await desktopBridge.synthesizeVoice({
          sessionId,
          text: chunk,
          voiceId: prefs.voiceId,
          languageHint: prefs.voiceLanguage,
          speed: prefs.voiceSpeed,
        });

        if (player.getGeneration() !== generation || activeTtsSessionId !== sessionId) {
          return;
        }
        if (result.fallbackUsed && result.fallbackReason) {
          set({ ttsNotice: result.fallbackReason });
        }

        const completed = await player.playWavBase64(result.audioBase64, generation);
        if (!completed || player.getGeneration() !== generation) {
          return;
        }
      }

      if (player.getGeneration() === generation && activeTtsSessionId === sessionId) {
        if (activeTtsMessageId) {
          spokenMessageIds.add(activeTtsMessageId);
        }
        activeTtsSessionId = null;
        activeTtsMessageId = null;
        if (get().sessionState === 'SPEAKING' || get().sessionState === 'PROCESSING') {
          applyState('IDLE');
        }
      }
    } catch (err) {
      if (player.getGeneration() !== generation || activeTtsSessionId !== sessionId) {
        return;
      }
      // Preserve textual response in chat even if speech synthesis fails
      const msg = err instanceof Error ? err.message : 'Unable to speak assistant response.';
      set({ voiceError: msg });
      activeTtsSessionId = null;
      activeTtsMessageId = null;
      resetTtsQueueState();
      if (get().sessionState !== 'ERROR') {
        applyState('ERROR');
      }
    } finally {
      ttsDrainActive = false;
    }
  };

  const handleChatStreamEvent = (evt: ChatStreamLifecycleEvent): void => {
    const prefs = useAppStore.getState().preferences;
    if (!prefs.voiceOutputEnabled || !desktopBridge.isElectronAvailable()) {
      return;
    }

    if (evt.type === 'start') {
      if (spokenMessageIds.has(evt.messageId)) {
        return;
      }
      const player = getPlayer();
      player.bumpGeneration();
      resetTtsQueueState(true);
      const voiceSid = get().activeSessionId ?? createVoiceSessionId();
      activeTtsSessionId = voiceSid;
      activeTtsMessageId = evt.messageId;
      set({ activeSessionId: voiceSid, voiceError: null });
      if (
        get().sessionState !== 'PROCESSING' &&
        canTransitionVoiceState(get().sessionState, 'PROCESSING')
      ) {
        applyState('PROCESSING');
      }
      return;
    }

    if (evt.type === 'delta' && evt.messageId === activeTtsMessageId && activeTtsSessionId) {
      ttsSawDeltas = true;
      ttsTextBuffer += evt.delta ?? '';
      const { chunks, remainder } = extractCompletedSpeechChunks(ttsTextBuffer, false, 300);
      ttsTextBuffer = remainder;
      if (chunks.length > 0) {
        for (const chunk of chunks) {
          if (ttsChunkQueue.length < 30) {
            ttsChunkQueue.push(chunk);
          }
        }
        void drainSpeechQueue(activeTtsSessionId, getPlayer().getGeneration());
      }
      return;
    }

    if (evt.type === 'complete' && evt.messageId === activeTtsMessageId && activeTtsSessionId) {
      if (spokenMessageIds.has(evt.messageId)) {
        return;
      }
      spokenMessageIds.add(evt.messageId);
      const sourceText = ttsSawDeltas ? ttsTextBuffer : (evt.fullText ?? '');
      const { chunks } = extractCompletedSpeechChunks(sourceText, true, 300);
      ttsTextBuffer = '';
      if (chunks.length > 0) {
        for (const chunk of chunks) {
          if (ttsChunkQueue.length < 30) {
            ttsChunkQueue.push(chunk);
          }
        }
        void drainSpeechQueue(activeTtsSessionId, getPlayer().getGeneration());
      } else if (!ttsDrainActive && ttsChunkQueue.length === 0) {
        activeTtsSessionId = null;
        activeTtsMessageId = null;
        if (get().sessionState === 'PROCESSING') {
          applyState('IDLE');
        }
      }
      return;
    }

    if (
      (evt.type === 'error' || evt.type === 'cancelled') &&
      evt.messageId === activeTtsMessageId
    ) {
      // Preserve partial spoken completion or abort on cancel
      if (evt.type === 'cancelled') {
        getPlayer().stop();
        resetTtsQueueState();
        activeTtsSessionId = null;
      }
    }
  };

  const ensureRecorder = (): PttAudioRecorder => {
    if (!recorderInstance) {
      recorderInstance = new PttAudioRecorder({
        onLevel: (level) => {
          if (get().sessionState === 'LISTENING') {
            set({ micLevel: level });
          }
        },
        onAutoStop: () => {
          if (get().sessionState === 'LISTENING') {
            void get().stopPushToTalk();
          }
        },
      });
    }
    return recorderInstance;
  };

  return {
    sessionState: 'IDLE',
    activeSessionId: null,
    micLevel: 0,
    pendingTranscript: null,
    transcriptLanguage: null,
    voiceCatalog: null,
    isLoadingVoices: false,
    micPermissionStatus: 'unknown',
    voiceError: null,
    ttsNotice: null,

    initializeVoiceIntegration: () => {
      if (!streamUnsubscribe) {
        streamUnsubscribe = subscribeToChatStream(handleChatStreamEvent);
      }
      if (desktopBridge.isElectronAvailable() && get().voiceCatalog === null) {
        void get().refreshVoices();
      }
    },

    refreshVoices: async () => {
      if (get().isLoadingVoices) {
        return;
      }
      set({ isLoadingVoices: true });
      try {
        const catalog = await desktopBridge.getVoiceCatalog();
        set({
          voiceCatalog: catalog,
          isLoadingVoices: false,
          ttsNotice: catalog.fallbackNotice,
        });
      } catch {
        set({ isLoadingVoices: false });
      }
    },

    startPushToTalk: async () => {
      const currentState = get().sessionState;

      // Prevent overlapping mic recording or duplicate STT while already starting/transcribing
      if (
        currentState === 'REQUESTING_PERMISSION' ||
        currentState === 'LISTENING' ||
        currentState === 'STOPPING_RECORDING' ||
        currentState === 'TRANSCRIBING'
      ) {
        return;
      }

      // If AI is currently speaking or processing, execute unified barge-in cancellation first
      if (isVoiceBusyState(currentState)) {
        await get().cancelVoice();
      }

      const prefs = useAppStore.getState().preferences;
      if (!prefs.voiceInputEnabled) {
        set({
          voiceError: 'Voice input is currently disabled in Settings > Voice.',
        });
        applyState('ERROR');
        return;
      }

      const sessionId = createVoiceSessionId();
      set({
        activeSessionId: sessionId,
        pendingTranscript: null,
        transcriptLanguage: null,
        voiceError: null,
        micLevel: 0,
      });
      applyState('REQUESTING_PERMISSION');

      try {
        const intentAck = await desktopBridge.setVoiceCaptureIntent({
          sessionId,
          active: true,
        });
        if (get().activeSessionId !== sessionId) {
          return;
        }
        if (!intentAck.authorized) {
          set({
            micPermissionStatus: 'denied',
            voiceError: intentAck.reason ?? 'Microphone authorization was denied by Electron Main.',
            activeSessionId: null,
          });
          applyState('ERROR');
          return;
        }

        const recorder = ensureRecorder();
        await recorder.start();
        if (get().activeSessionId !== sessionId) {
          recorder.abort();
          void desktopBridge.setVoiceCaptureIntent({ sessionId, active: false });
          return;
        }
        set({ micPermissionStatus: 'granted' });
        applyState('LISTENING');
      } catch (err) {
        await desktopBridge.setVoiceCaptureIntent({ sessionId, active: false });
        if (get().activeSessionId !== sessionId) {
          return;
        }
        const errName = err instanceof Error ? err.name : '';
        const nextPerm: MicPermissionStatus =
          errName === 'permission_denied'
            ? 'denied'
            : errName === 'device_unavailable'
              ? 'unavailable'
              : get().micPermissionStatus;
        set({
          micPermissionStatus: nextPerm,
          voiceError: err instanceof Error ? err.message : 'Unable to start microphone capture.',
          activeSessionId: null,
          micLevel: 0,
        });
        applyState('ERROR');
      }
    },

    stopPushToTalk: async () => {
      const currentState = get().sessionState;
      const sessionId = get().activeSessionId;
      if (currentState !== 'LISTENING' || !sessionId) {
        return;
      }

      applyState('STOPPING_RECORDING');
      set({ micLevel: 0 });

      const recorder = ensureRecorder();
      let captured;
      try {
        captured = recorder.stop();
      } catch (err) {
        await desktopBridge.setVoiceCaptureIntent({ sessionId, active: false });
        set({
          voiceError: err instanceof Error ? err.message : 'No microphone audio captured.',
          activeSessionId: null,
        });
        applyState('ERROR');
        return;
      }

      // Revoke Main PTT mic lease immediately once recording stops
      await desktopBridge.setVoiceCaptureIntent({ sessionId, active: false });
      if (get().activeSessionId !== sessionId) {
        return;
      }

      applyState('TRANSCRIBING');
      try {
        const language = useAppStore.getState().preferences.voiceLanguage;
        const result = await desktopBridge.transcribeVoice({
          sessionId,
          audioBase64: captured.audioBase64,
          mimeType: 'audio/wav',
          durationMs: captured.durationMs,
          language,
        });

        if (get().activeSessionId !== sessionId) {
          return;
        }

        const cleanedTranscript = result.transcript.trim();
        if (!cleanedTranscript) {
          set({
            voiceError:
              'No intelligible speech detected. Speak clearly and confirm your microphone level.',
            activeSessionId: null,
          });
          applyState('ERROR');
          return;
        }

        const autoSend = useAppStore.getState().preferences.autoSendVoiceTranscript;
        set({
          pendingTranscript: cleanedTranscript,
          transcriptLanguage: result.languageDetected,
        });

        if (autoSend) {
          await get().confirmTranscript(cleanedTranscript);
          return;
        }

        applyState('AWAITING_CONFIRMATION');
      } catch (err) {
        if (get().activeSessionId !== sessionId) {
          return;
        }
        set({
          voiceError: err instanceof Error ? err.message : 'Speech-to-Text transcription failed.',
          activeSessionId: null,
        });
        applyState('ERROR');
      }
    },

    confirmTranscript: async (editedText: string) => {
      const trimmed = editedText.trim();
      const state = get().sessionState;
      if (!trimmed || (state !== 'AWAITING_CONFIRMATION' && state !== 'TRANSCRIBING')) {
        return;
      }

      const sessionId = get().activeSessionId ?? createVoiceSessionId();
      set({
        pendingTranscript: null,
        voiceError: null,
        activeSessionId: sessionId,
      });
      applyState('PROCESSING');

      await useChatStore.getState().sendMessage(trimmed);

      // If voice output was disabled, return to IDLE cleanly once response finishes
      if (
        !useAppStore.getState().preferences.voiceOutputEnabled &&
        get().activeSessionId === sessionId
      ) {
        set({ activeSessionId: null });
        applyState('IDLE');
      }
    },

    discardTranscript: () => {
      set({
        pendingTranscript: null,
        transcriptLanguage: null,
        activeSessionId: null,
        voiceError: null,
      });
      applyState('IDLE');
    },

    cancelVoice: async () => {
      const previousSessionId = get().activeSessionId;
      const ttsSid = activeTtsSessionId;

      // 1. Invalidate active session & halt playback immediately
      set({
        activeSessionId: null,
        pendingTranscript: null,
        micLevel: 0,
      });
      activeTtsSessionId = null;
      resetTtsQueueState();
      getPlayer().stop();

      // 2. Stop mic hardware & AudioWorklet immediately
      recorderInstance?.abort();

      // 3. Cancel active chat generation if running
      useChatStore.getState().cancelGeneration();

      // 4. Transition cleanly to INTERRUPTED
      const current = get().sessionState;
      if (current !== 'IDLE' && current !== 'INTERRUPTED') {
        applyState('INTERRUPTED');
      }

      // 5. Revoke Main PTT lease & cancel Main/FastAPI voice work cleanly
      const idsToCancel = new Set<string>();
      if (previousSessionId) {
        idsToCancel.add(previousSessionId);
      }
      if (ttsSid) {
        idsToCancel.add(ttsSid);
      }
      const cleanupOps: Array<Promise<unknown>> = [];
      for (const sid of idsToCancel) {
        cleanupOps.push(desktopBridge.setVoiceCaptureIntent({ sessionId: sid, active: false }));
        cleanupOps.push(desktopBridge.cancelVoiceSession(sid));
      }
      if (cleanupOps.length > 0) {
        await Promise.allSettled(cleanupOps);
      }
    },

    testVoicePlayback: async () => {
      const currentState = get().sessionState;
      if (isVoiceBusyState(currentState)) {
        await get().cancelVoice();
      }
      const sessionId = createVoiceSessionId();
      const player = getPlayer();
      const generation = player.bumpGeneration();
      activeTtsSessionId = sessionId;
      activeTtsMessageId = null;
      set({ activeSessionId: sessionId, voiceError: null, ttsNotice: null });
      applyState('SPEAKING');

      try {
        const prefs = useAppStore.getState().preferences;
        const result = await desktopBridge.synthesizeVoice({
          sessionId,
          text: 'Namaste! Saarthi voice synthesis is active and ready.',
          voiceId: prefs.voiceId,
          languageHint: prefs.voiceLanguage,
          speed: prefs.voiceSpeed,
        });
        if (player.getGeneration() !== generation || get().activeSessionId !== sessionId) {
          return;
        }
        if (result.fallbackUsed && result.fallbackReason) {
          set({ ttsNotice: result.fallbackReason });
        }
        const completed = await player.playWavBase64(result.audioBase64, generation);
        if (completed && get().activeSessionId === sessionId) {
          set({ activeSessionId: null });
          applyState('IDLE');
        }
      } catch (err) {
        if (get().activeSessionId === sessionId) {
          set({
            voiceError: err instanceof Error ? err.message : 'Unable to play test voice.',
            activeSessionId: null,
          });
          applyState('ERROR');
        }
      } finally {
        if (activeTtsSessionId === sessionId) {
          activeTtsSessionId = null;
        }
      }
    },

    dismissVoiceError: () => {
      set({ voiceError: null });
      if (get().sessionState === 'ERROR' || get().sessionState === 'INTERRUPTED') {
        applyState('IDLE');
      }
    },

    resetToIdle: () => {
      set({ voiceError: null, pendingTranscript: null, micLevel: 0, activeSessionId: null });
      applyState('IDLE');
    },
  };
});
