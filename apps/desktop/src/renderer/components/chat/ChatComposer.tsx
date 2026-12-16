import { useState, type KeyboardEvent, type ReactElement, type SyntheticEvent } from 'react';
import { Mic, Send, Square } from 'lucide-react';
import type { VoiceSessionState } from '@shared/contracts';

interface ChatComposerProps {
  disabled: boolean;
  onSend: (prompt: string) => void;
  onCancel?: () => void;
  voiceLiveMode?: boolean;
  voiceInputEnabled?: boolean;
  voiceSessionState?: VoiceSessionState;
  onStartPtt?: () => void;
  onStopPtt?: () => void;
}

export function ChatComposer({
  disabled,
  onSend,
  onCancel,
  voiceLiveMode = false,
  voiceInputEnabled = false,
  voiceSessionState = 'IDLE',
  onStartPtt,
  onStopPtt,
}: ChatComposerProps): ReactElement {
  const [draft, setDraft] = useState('');

  const submitDraft = (): void => {
    const trimmed = draft.trim();
    if (!trimmed || disabled) {
      return;
    }
    setDraft('');
    onSend(trimmed);
  };

  const handleSubmit = (event: SyntheticEvent): void => {
    event.preventDefault();
    submitDraft();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      submitDraft();
    }
  };

  const isListening = voiceSessionState === 'LISTENING';
  const isVoiceCaptureBusy =
    voiceSessionState === 'REQUESTING_PERMISSION' ||
    voiceSessionState === 'STOPPING_RECORDING' ||
    voiceSessionState === 'TRANSCRIBING';

  return (
    <form
      onSubmit={handleSubmit}
      className="border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5"
    >
      <label htmlFor="chat-composer-input" className="sr-only">
        Message Saarthi
      </label>
      <div className="flex items-end gap-2.5">
        <textarea
          id="chat-composer-input"
          rows={2}
          value={draft}
          disabled={disabled}
          onChange={(event) => {
            setDraft(event.target.value);
          }}
          onKeyDown={handleKeyDown}
          placeholder="Type a message (Enter to send, Shift+Enter for a new line)..."
          className="max-h-36 min-h-[48px] flex-1 resize-y rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3.5 py-2.5 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] disabled:opacity-60"
        />

        {voiceLiveMode && onStartPtt && onStopPtt ? (
          <button
            type="button"
            disabled={(!voiceInputEnabled && !isListening) || isVoiceCaptureBusy}
            onClick={isListening ? onStopPtt : onStartPtt}
            aria-label={isListening ? 'Stop voice recording' : 'Push to Talk microphone'}
            title={
              !voiceInputEnabled
                ? 'Enable Voice Input in Settings > Voice'
                : isListening
                  ? 'Click to stop recording and transcribe'
                  : 'Push-to-Talk (Ctrl+Shift+M)'
            }
            className={`inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border transition-colors ${
              isListening
                ? 'border-cyan-400 bg-cyan-500/25 text-cyan-100'
                : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-cyan-300'
            } disabled:cursor-not-allowed disabled:opacity-45`}
          >
            {isListening ? (
              <Square className="h-4 w-4 fill-current" aria-hidden="true" />
            ) : (
              <Mic className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        ) : null}

        {disabled && onCancel ? (
          <button
            type="button"
            onClick={onCancel}
            aria-label="Stop response"
            className="inline-flex h-11 items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/15 px-4 text-sm font-semibold text-rose-200 transition-colors hover:bg-rose-500/25"
          >
            <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
            <span>Stop</span>
          </button>
        ) : (
          <button
            type="submit"
            disabled={disabled || !draft.trim()}
            aria-label="Send message"
            className="inline-flex h-11 items-center gap-2 rounded-xl bg-gradient-to-r from-cyan-500 to-blue-600 px-4 text-sm font-semibold text-slate-950 transition-opacity hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <Send className="h-4 w-4" aria-hidden="true" />
            <span>Send</span>
          </button>
        )}
      </div>
    </form>
  );
}
