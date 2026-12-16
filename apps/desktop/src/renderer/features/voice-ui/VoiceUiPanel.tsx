import type { ReactElement } from 'react';
import { MicOff } from 'lucide-react';
import type { VoiceVisualState } from '@renderer/types/ui';
import { Badge } from '@renderer/components/common/Badge';
import { SaarthiOrb } from '@renderer/components/assistant/SaarthiOrb';

interface VoiceUiPanelProps {
  state: VoiceVisualState;
  reducedMotion: boolean;
  onSelectState: (state: VoiceVisualState) => void;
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
}: VoiceUiPanelProps): ReactElement {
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
        No real microphone capture or TTS active in Phase 3.
      </p>

      <SaarthiOrb state={state} reducedMotion={reducedMotion} />

      <div className="mt-3 grid grid-cols-2 gap-1.5" role="group" aria-label="Simulate voice state">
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
