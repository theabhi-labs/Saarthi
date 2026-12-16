import type { ReactElement } from 'react';
import { Mic, MicOff, Square, Volume2, VolumeX } from 'lucide-react';
import type { VoiceLanguage, VoiceSessionState } from '@shared/contracts';
import type { VoiceVisualState } from '@renderer/types/ui';
import { Badge } from '@renderer/components/common/Badge';
import { SaarthiOrb } from '@renderer/components/assistant/SaarthiOrb';
import { isVoiceBusyState } from '@renderer/voice/voiceStateMachine';

interface VoiceUiPanelProps {
  state: VoiceVisualState;
  reducedMotion: boolean;
  onSelectState: (state: VoiceVisualState) => void;
  liveMode?: boolean;
  sessionState?: VoiceSessionState;
  micLevel?: number;
  voiceInputEnabled?: boolean;
  voiceOutputEnabled?: boolean;
  voiceLanguage?: VoiceLanguage;
  ttsNotice?: string | null;
  onStartPtt?: () => void;
  onStopPtt?: () => void;
  onCancelVoice?: () => void;
  onToggleVoiceOutput?: () => void;
}

const VOICE_STATES: Array<{ id: VoiceVisualState; label: string }> = [
  { id: 'idle', label: 'Idle' },
  { id: 'listening', label: 'Listening' },
  { id: 'processing', label: 'Processing' },
  { id: 'speaking', label: 'Speaking' },
  { id: 'interrupted', label: 'Interrupted' },
  { id: 'error', label: 'Error' },
];

export function VoiceUiPanel({
  state,
  reducedMotion,
  onSelectState,
  liveMode = false,
  sessionState = 'IDLE',
  micLevel = 0,
  voiceInputEnabled = false,
  voiceOutputEnabled = false,
  voiceLanguage = 'auto',
  ttsNotice = null,
  onStartPtt,
  onStopPtt,
  onCancelVoice,
  onToggleVoiceOutput,
}: VoiceUiPanelProps): ReactElement {
  const isListening = sessionState === 'LISTENING';
  const isRequestingPermission = sessionState === 'REQUESTING_PERMISSION';
  const isTranscribing = sessionState === 'STOPPING_RECORDING' || sessionState === 'TRANSCRIBING';
  const isSpeaking = sessionState === 'SPEAKING';
  const isBusy = isVoiceBusyState(sessionState);

  if (!liveMode) {
    return (
      <section
        aria-labelledby="voice-ui-heading"
        className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4"
      >
        <div className="flex items-center justify-between gap-2">
          <h2 id="voice-ui-heading" className="text-sm font-semibold text-[var(--text-primary)]">
            Voice Interface States
          </h2>
          <Badge tone="amber">Visual Preview</Badge>
        </div>

        <p className="mt-1.5 flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
          <MicOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          No real microphone capture or TTS active in Phase 3 preview.
        </p>

        <SaarthiOrb state={state} reducedMotion={reducedMotion} />

        <div
          className="mt-3 grid grid-cols-2 gap-1.5"
          role="group"
          aria-label="Simulate voice state"
        >
          {VOICE_STATES.map((item) => {
            const active = state === item.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  onSelectState(item.id);
                }}
                className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? 'border-[var(--border-strong)] bg-[var(--accent-soft)] text-[var(--accent-cyan)]'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>
      </section>
    );
  }

  const levelPct = Math.min(100, Math.round(micLevel * 100));

  return (
    <section
      aria-labelledby="voice-ui-heading"
      className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 id="voice-ui-heading" className="text-sm font-semibold text-[var(--text-primary)]">
          Push-to-Talk Voice
        </h2>
        <Badge tone={voiceInputEnabled ? 'cyan' : 'neutral'}>
          {voiceInputEnabled ? `PTT (${voiceLanguage.toUpperCase()})` : 'Mic Off'}
        </Badge>
      </div>

      <SaarthiOrb
        state={state}
        reducedMotion={reducedMotion}
        sessionState={sessionState}
        micLevel={micLevel}
        liveMode={true}
      />

      {isListening ? (
        <div className="mb-3 space-y-1">
          <div className="flex items-center justify-between text-[11px] text-cyan-300">
            <span>Listening (max 45s)</span>
            <span>{String(levelPct)}%</span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-elevated)]">
            <div
              className="h-full bg-cyan-400 transition-all duration-75"
              style={{ width: `${String(Math.max(6, levelPct))}%` }}
            />
          </div>
        </div>
      ) : null}

      <div className="flex flex-col gap-2">
        {isListening ? (
          <button
            type="button"
            onClick={onStopPtt}
            aria-label="Stop recording and transcribe"
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-cyan-400/50 bg-cyan-500/20 px-3 py-2 text-xs font-semibold text-cyan-100 hover:bg-cyan-500/30"
          >
            <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
            Stop &amp; Transcribe
          </button>
        ) : (
          <button
            type="button"
            disabled={!voiceInputEnabled || isRequestingPermission || isTranscribing}
            onClick={onStartPtt}
            aria-label="Start Push-to-Talk recording"
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-[var(--border-strong)] bg-[var(--accent-soft)] px-3 py-2 text-xs font-semibold text-[var(--accent-cyan)] hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <Mic className="h-3.5 w-3.5" aria-hidden="true" />
            {isRequestingPermission
              ? 'Requesting Mic...'
              : isTranscribing
                ? 'Transcribing...'
                : 'Push to Talk (Ctrl+Shift+M)'}
          </button>
        )}

        <div className="grid grid-cols-2 gap-1.5">
          {onToggleVoiceOutput ? (
            <button
              type="button"
              onClick={onToggleVoiceOutput}
              aria-pressed={voiceOutputEnabled}
              aria-label="Toggle spoken replies"
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            >
              {voiceOutputEnabled ? (
                <Volume2 className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
              ) : (
                <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{voiceOutputEnabled ? 'Speech On' : 'Speech Off'}</span>
            </button>
          ) : null}

          {onCancelVoice ? (
            <button
              type="button"
              disabled={!isBusy && sessionState !== 'AWAITING_CONFIRMATION'}
              onClick={onCancelVoice}
              aria-label={isSpeaking ? 'Stop speaking' : 'Cancel active voice operation'}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2.5 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Square className="h-3 w-3 fill-current" aria-hidden="true" />
              <span>{isSpeaking ? 'Stop Speaking' : 'Cancel'}</span>
            </button>
          ) : null}
        </div>
      </div>

      {ttsNotice ? (
        <p className="mt-2.5 rounded-lg border border-amber-500/25 bg-amber-500/10 px-2.5 py-1.5 text-[11px] leading-snug text-amber-200">
          {ttsNotice}
        </p>
      ) : null}
    </section>
  );
}
