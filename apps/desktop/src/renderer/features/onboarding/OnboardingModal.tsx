import { useState, type ReactElement } from 'react';
import { ArrowLeft, ArrowRight, CheckCircle2, Shield, Sparkles, X } from 'lucide-react';
import type { ReducedMotionMode, ThemeMode, UiPreferences } from '@shared/contracts';
import { Badge } from '@renderer/components/common/Badge';

interface OnboardingModalProps {
  open: boolean;
  preferences: UiPreferences;
  onUpdatePreferences: (patch: Partial<UiPreferences>) => void;
  onComplete: () => void;
  onSkip: () => void;
}

const TOTAL_STEPS = 5;

export function OnboardingModal({
  open,
  preferences,
  onUpdatePreferences,
  onComplete,
  onSkip,
}: OnboardingModalProps): ReactElement | null {
  const [step, setStep] = useState(0);

  if (!open) {
    return null;
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="onboarding-title"
    >
      <div className="w-full max-w-xl rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-6 shadow-2xl">
        <div className="flex items-center justify-between gap-2">
          <Badge tone="cyan">
            <Sparkles className="h-3 w-3" aria-hidden="true" />
            Step {step + 1} of {TOTAL_STEPS}
          </Badge>
          <button
            type="button"
            onClick={onSkip}
            aria-label="Skip onboarding"
            className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
          >
            Skip
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-5 min-h-[200px]">
          {step === 0 ? (
            <div className="space-y-3">
              <h2
                id="onboarding-title"
                className="text-xl font-semibold text-[var(--text-primary)]"
              >
                Welcome to Saarthi
              </h2>
              <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                Saarthi is your Personal AI Operating Assistant for Windows — designed for natural
                English, Hindi, and Hinglish workflows with transparent privacy and user-approved
                automation.
              </p>
            </div>
          ) : null}

          {step === 1 ? (
            <div className="space-y-3">
              <h2
                id="onboarding-title"
                className="text-xl font-semibold text-[var(--text-primary)]"
              >
                What Is Active in Phase 3
              </h2>
              <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                This release establishes the Saarthi desktop shell, Home dashboard, isolated mock
                chat preview, visual voice states, and UI preferences. Real AI reasoning, voice
                audio, memory search, and desktop automation will arrive in Phases 4–8.
              </p>
            </div>
          ) : null}

          {step === 2 ? (
            <div className="space-y-4">
              <h2
                id="onboarding-title"
                className="text-xl font-semibold text-[var(--text-primary)]"
              >
                Interface Preferences
              </h2>
              <div className="grid gap-2 sm:grid-cols-2">
                {(['dark', 'light'] as ThemeMode[]).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    onClick={() => {
                      onUpdatePreferences({ theme: mode });
                    }}
                    className={`rounded-xl border px-4 py-2.5 text-left text-sm font-medium capitalize ${
                      preferences.theme === mode
                        ? 'border-[var(--border-strong)] bg-[var(--accent-soft)] text-[var(--accent-cyan)]'
                        : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]'
                    }`}
                  >
                    {mode} Theme {mode === 'dark' ? '(Default)' : ''}
                  </button>
                ))}
              </div>
              <div>
                <label
                  htmlFor="onboarding-motion"
                  className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                >
                  Animation Preference
                </label>
                <select
                  id="onboarding-motion"
                  value={preferences.reducedMotionMode}
                  onChange={(event) => {
                    onUpdatePreferences({
                      reducedMotionMode: event.target.value as ReducedMotionMode,
                    });
                  }}
                  className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-sm text-[var(--text-primary)]"
                >
                  <option value="system">Follow Windows Setting</option>
                  <option value="always">Reduce Motion</option>
                  <option value="off">Allow Subtle Motion</option>
                </select>
              </div>
            </div>
          ) : null}

          {step === 3 ? (
            <div className="space-y-3">
              <h2
                id="onboarding-title"
                className="text-xl font-semibold text-[var(--text-primary)]"
              >
                Privacy & Permission Expectations
              </h2>
              <div className="flex items-start gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4">
                <Shield className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" aria-hidden="true" />
                <div className="space-y-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
                  <p>
                    Saarthi never asks for API keys or personal details during Phase 3 setup, and
                    runs no background microphone or filesystem automation.
                  </p>
                  <p>
                    In future phases, sensitive or external actions will require explicit per-action
                    approval cards, and cloud data transfers will be clearly disclosed.
                  </p>
                </div>
              </div>
            </div>
          ) : null}

          {step === 4 ? (
            <div className="space-y-3">
              <div className="flex items-center gap-2 text-emerald-400">
                <CheckCircle2 className="h-6 w-6" aria-hidden="true" />
                <h2
                  id="onboarding-title"
                  className="text-xl font-semibold text-[var(--text-primary)]"
                >
                  Saarthi Is Ready
                </h2>
              </div>
              <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                You can explore the Home dashboard, test the isolated Assistant chat preview,
                inspect Voice UI states, or adjust appearance settings anytime.
              </p>
            </div>
          ) : null}
        </div>

        <div className="mt-6 flex items-center justify-between border-t border-[var(--border-subtle)] pt-4">
          <button
            type="button"
            disabled={step === 0}
            onClick={() => {
              setStep((prev) => Math.max(0, prev - 1));
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2 text-xs font-medium text-[var(--text-primary)] disabled:opacity-40"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Back
          </button>

          {step < TOTAL_STEPS - 1 ? (
            <button
              type="button"
              onClick={() => {
                setStep((prev) => Math.min(TOTAL_STEPS - 1, prev + 1));
              }}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-cyan-500 to-blue-600 px-4 py-2 text-xs font-semibold text-slate-950"
            >
              Next
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onComplete}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-cyan-500 to-blue-600 px-4 py-2 text-xs font-semibold text-slate-950"
            >
              Finish Setup
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
