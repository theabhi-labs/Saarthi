import type { ReactElement } from 'react';
import { motion } from 'framer-motion';
import type { VoiceSessionState } from '@shared/contracts';
import type { VoiceVisualState } from '@renderer/types/ui';
import { formatVoiceStateLabel } from '@renderer/voice/voiceStateMachine';

interface SaarthiOrbProps {
  state: VoiceVisualState;
  reducedMotion: boolean;
  sessionState?: VoiceSessionState;
  micLevel?: number;
  liveMode?: boolean;
}

const STATE_STYLES: Record<
  VoiceVisualState,
  { ring: string; core: string; label: string; scale: number }
> = {
  idle: {
    ring: 'border-cyan-400/30',
    core: 'from-cyan-400/30 via-blue-500/20 to-slate-900',
    label: 'Idle',
    scale: 1,
  },
  listening: {
    ring: 'border-cyan-400/80',
    core: 'from-cyan-400/60 via-sky-500/40 to-blue-900',
    label: 'Listening (Simulated)',
    scale: 1.07,
  },
  processing: {
    ring: 'border-blue-400/80',
    core: 'from-blue-400/60 via-indigo-500/40 to-slate-900',
    label: 'Processing (Simulated)',
    scale: 1.03,
  },
  speaking: {
    ring: 'border-emerald-400/75',
    core: 'from-emerald-400/55 via-cyan-500/35 to-slate-900',
    label: 'Speaking (Simulated)',
    scale: 1.06,
  },
  interrupted: {
    ring: 'border-amber-400/80',
    core: 'from-amber-400/55 via-orange-500/30 to-slate-900',
    label: 'Interrupted (Simulated)',
    scale: 0.96,
  },
  error: {
    ring: 'border-rose-400/85',
    core: 'from-rose-500/55 via-rose-700/30 to-slate-900',
    label: 'Error (Simulated)',
    scale: 0.98,
  },
};

export function SaarthiOrb({
  state,
  reducedMotion,
  sessionState,
  micLevel = 0,
  liveMode = false,
}: SaarthiOrbProps): ReactElement {
  const style = STATE_STYLES[state];
  const displayLabel = liveMode && sessionState ? formatVoiceStateLabel(sessionState) : style.label;
  const dynamicScale =
    reducedMotion || !liveMode || sessionState !== 'LISTENING'
      ? reducedMotion
        ? 1
        : style.scale
      : 1 + Math.min(0.14, micLevel * 0.2);

  return (
    <div
      className="flex flex-col items-center justify-center py-3"
      role="img"
      aria-label={`Saarthi voice state: ${displayLabel}`}
    >
      <div className="relative flex h-28 w-28 items-center justify-center">
        {/* Outer orbital ring (pure SVG/CSS, zero Three.js) */}
        <svg className="absolute inset-0 h-full w-full" viewBox="0 0 120 120" aria-hidden="true">
          <circle
            cx="60"
            cy="60"
            r="54"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeDasharray={state === 'processing' ? '10 6' : 'none'}
            className="text-cyan-400/30"
          />
        </svg>

        <motion.div
          animate={{ scale: dynamicScale }}
          transition={{ duration: 0.2, ease: 'easeOut' }}
          className={`flex h-20 w-20 items-center justify-center rounded-full border-2 bg-gradient-to-br shadow-lg ${style.ring} ${style.core}`}
        >
          <span className="text-xs font-semibold tracking-wider text-slate-100 uppercase">
            Saarthi
          </span>
        </motion.div>
      </div>
      <span className="mt-2 text-xs font-medium text-[var(--text-secondary)]">{displayLabel}</span>
    </div>
  );
}
