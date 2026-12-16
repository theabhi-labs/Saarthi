import { useEffect, useState, type ReactElement } from 'react';
import {
  AlertCircle,
  Check,
  Mic,
  RefreshCw,
  RotateCcw,
  Square,
  Trash2,
  Volume2,
  X,
} from 'lucide-react';
import type {
  AiProviderStatusPayload,
  SidecarStatusPayload,
  VoiceLanguage,
  VoiceSessionState,
} from '@shared/contracts';
import type { ChatErrorState, ChatMessage, VoiceVisualState } from '@renderer/types/ui';
import { Badge } from '@renderer/components/common/Badge';
import { ConfirmDialog } from '@renderer/components/common/ConfirmDialog';
import { VoiceUiPanel } from '@renderer/features/voice-ui/VoiceUiPanel';
import { ChatComposer } from './ChatComposer';
import { MessageList } from './MessageList';

interface ChatWorkspaceProps {
  messages: ChatMessage[];
  isThinking: boolean;
  isStreaming?: boolean;
  serviceMode?: 'mock-phase-3' | 'live-backend';
  aiStatus?: AiProviderStatusPayload | null;
  sidecarStatus?: SidecarStatusPayload | null;
  error: ChatErrorState | null;
  voiceVisualState: VoiceVisualState;
  reducedMotion: boolean;
  onSendMessage: (prompt: string) => void;
  onCancelGeneration?: () => void;
  onRetry: () => void;
  onDismissError: () => void;
  onClearConversation: () => void;
  onSelectVoiceState: (state: VoiceVisualState) => void;
  voiceLiveMode?: boolean;
  voiceSessionState?: VoiceSessionState;
  voiceMicLevel?: number;
  voiceInputEnabled?: boolean;
  voiceOutputEnabled?: boolean;
  voiceLanguage?: VoiceLanguage;
  pendingTranscript?: string | null;
  transcriptLanguage?: string | null;
  voiceError?: string | null;
  ttsNotice?: string | null;
  onStartPtt?: () => void;
  onStopPtt?: () => void;
  onConfirmTranscript?: (editedText: string) => void;
  onDiscardTranscript?: () => void;
  onRetakeVoice?: () => void;
  onCancelVoice?: () => void;
  onDismissVoiceError?: () => void;
  onToggleVoiceOutput?: () => void;
}

function getProviderBadge(
  serviceMode: 'mock-phase-3' | 'live-backend',
  aiStatus: AiProviderStatusPayload | null | undefined,
  sidecarStatus: SidecarStatusPayload | null | undefined
): { tone: 'cyan' | 'emerald' | 'amber' | 'neutral'; label: string } {
  if (serviceMode === 'mock-phase-3') {
    return { tone: 'cyan', label: 'Mock Service (Phase 3)' };
  }
  if (!aiStatus || aiStatus.status === 'sidecar_unavailable') {
    const state = sidecarStatus?.state ?? 'starting';
    return {
      tone: state === 'failed' ? 'amber' : 'neutral',
      label: `Sidecar: ${state}`,
    };
  }
  if (aiStatus.status === 'ready') {
    return { tone: 'emerald', label: `Gemini • ${aiStatus.defaultModel}` };
  }
  if (aiStatus.status === 'mock_mode') {
    return { tone: 'cyan', label: `Backend Mock • ${aiStatus.defaultModel}` };
  }
  if (aiStatus.status === 'missing_credentials') {
    return { tone: 'amber', label: 'Gemini Credentials Not Set' };
  }
  return { tone: 'amber', label: 'AI Provider Error' };
}

export function ChatWorkspace({
  messages,
  isThinking,
  isStreaming = false,
  serviceMode = 'mock-phase-3',
  aiStatus = null,
  sidecarStatus = null,
  error,
  voiceVisualState,
  reducedMotion,
  onSendMessage,
  onCancelGeneration,
  onRetry,
  onDismissError,
  onClearConversation,
  onSelectVoiceState,
  voiceLiveMode = false,
  voiceSessionState = 'IDLE',
  voiceMicLevel = 0,
  voiceInputEnabled = false,
  voiceOutputEnabled = false,
  voiceLanguage = 'auto',
  pendingTranscript = null,
  transcriptLanguage = null,
  voiceError = null,
  ttsNotice = null,
  onStartPtt,
  onStopPtt,
  onConfirmTranscript,
  onDiscardTranscript,
  onRetakeVoice,
  onCancelVoice,
  onDismissVoiceError,
  onToggleVoiceOutput,
}: ChatWorkspaceProps): ReactElement {
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);
  const [editableTranscript, setEditableTranscript] = useState('');

  useEffect(() => {
    setEditableTranscript(pendingTranscript ?? '');
  }, [pendingTranscript]);

  const badge = getProviderBadge(serviceMode, aiStatus, sidecarStatus);
  const isBusy = isThinking || isStreaming;
  const isReviewOpen =
    voiceLiveMode && voiceSessionState === 'AWAITING_CONFIRMATION' && pendingTranscript !== null;

  return (
    <div className="mx-auto grid h-full max-w-6xl gap-4 lg:grid-cols-[1fr_290px]">
      <section
        aria-label="Assistant chat"
        className="flex min-h-[460px] flex-col overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-card)]"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold text-[var(--text-primary)]">
              Saarthi Assistant
            </span>
            <Badge tone={badge.tone}>{badge.label}</Badge>
          </div>

          <button
            type="button"
            disabled={messages.length === 0 && !isBusy}
            onClick={() => {
              setConfirmClearOpen(true);
            }}
            aria-label="Clear conversation"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-rose-400 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            Clear
          </button>
        </div>

        {serviceMode === 'live-backend' && aiStatus && !aiStatus.ready ? (
          <div
            role="status"
            className="mx-4 mt-3 rounded-xl border border-amber-500/35 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200"
          >
            <strong className="font-semibold">AI Status:</strong> {aiStatus.message}
          </div>
        ) : null}

        {voiceLiveMode && voiceSessionState === 'SPEAKING' && onCancelVoice ? (
          <div
            role="status"
            className="mx-4 mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-100"
          >
            <span className="flex items-center gap-2 font-medium">
              <Volume2 className="h-4 w-4 text-emerald-400" aria-hidden="true" />
              Saarthi is speaking response aloud (press Esc or Stop Speaking to interrupt)
            </span>
            <button
              type="button"
              onClick={onCancelVoice}
              className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/20 px-2.5 py-1 font-semibold text-rose-100 hover:bg-rose-500/30"
            >
              <Square className="h-3 w-3 fill-current" aria-hidden="true" />
              Stop Speaking
            </button>
          </div>
        ) : null}

        {voiceError ? (
          <div
            role="alert"
            className="mx-4 mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200"
          >
            <div className="flex items-center gap-2">
              <Mic className="h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
              <span>{voiceError}</span>
            </div>
            {onDismissVoiceError ? (
              <button
                type="button"
                onClick={onDismissVoiceError}
                aria-label="Dismiss voice error"
                className="rounded-md p-1 hover:bg-amber-500/20"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        ) : null}

        {error ? (
          <div
            role="alert"
            className="mx-4 mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200"
          >
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
              <span>{error.message}</span>
            </div>
            <div className="flex items-center gap-1.5">
              {error.retryable ? (
                <button
                  type="button"
                  onClick={onRetry}
                  className="inline-flex items-center gap-1 rounded-md bg-rose-500/20 px-2.5 py-1 font-medium text-rose-100 hover:bg-rose-500/30"
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                  Retry
                </button>
              ) : null}
              <button
                type="button"
                onClick={onDismissError}
                aria-label="Dismiss error"
                className="rounded-md p-1 hover:bg-rose-500/20"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>
        ) : null}

        <MessageList
          messages={messages}
          isThinking={isThinking}
          isStreaming={isStreaming}
          serviceMode={serviceMode}
          onSelectSuggestion={onSendMessage}
        />

        {isReviewOpen && onConfirmTranscript && onDiscardTranscript ? (
          <div
            aria-label="Review transcribed speech"
            className="border-t border-cyan-500/35 bg-cyan-950/20 p-3.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-cyan-200">
                Review Voice Transcript
                {transcriptLanguage ? ` (${transcriptLanguage})` : ''}
              </span>
              <span className="text-[var(--text-muted)]">Edit text before sending to Gemini</span>
            </div>
            <label htmlFor="voice-transcript-review" className="sr-only">
              Edit recognized voice transcript
            </label>
            <textarea
              id="voice-transcript-review"
              rows={2}
              value={editableTranscript}
              onChange={(event) => {
                setEditableTranscript(event.target.value);
              }}
              className="mt-2 w-full resize-y rounded-xl border border-cyan-500/40 bg-[var(--bg-canvas)] px-3 py-2 text-sm text-[var(--text-primary)]"
            />
            <div className="mt-2 flex flex-wrap items-center justify-end gap-2">
              {onRetakeVoice ? (
                <button
                  type="button"
                  onClick={onRetakeVoice}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  Retake
                </button>
              ) : null}
              <button
                type="button"
                onClick={onDiscardTranscript}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-rose-300"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                Discard
              </button>
              <button
                type="button"
                disabled={!editableTranscript.trim()}
                onClick={() => {
                  onConfirmTranscript(editableTranscript);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-cyan-500 to-blue-600 px-3.5 py-1.5 text-xs font-semibold text-slate-950 hover:opacity-95 disabled:opacity-45"
              >
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                Confirm &amp; Send
              </button>
            </div>
          </div>
        ) : null}

        <ChatComposer
          disabled={isBusy}
          onSend={onSendMessage}
          {...(onCancelGeneration ? { onCancel: onCancelGeneration } : {})}
          voiceLiveMode={voiceLiveMode}
          voiceInputEnabled={voiceInputEnabled}
          voiceSessionState={voiceSessionState}
          {...(onStartPtt ? { onStartPtt } : {})}
          {...(onStopPtt ? { onStopPtt } : {})}
        />
      </section>

      <aside className="space-y-4">
        <VoiceUiPanel
          state={voiceVisualState}
          reducedMotion={reducedMotion}
          onSelectState={onSelectVoiceState}
          liveMode={voiceLiveMode}
          sessionState={voiceSessionState}
          micLevel={voiceMicLevel}
          voiceInputEnabled={voiceInputEnabled}
          voiceOutputEnabled={voiceOutputEnabled}
          voiceLanguage={voiceLanguage}
          ttsNotice={ttsNotice}
          {...(onStartPtt ? { onStartPtt } : {})}
          {...(onStopPtt ? { onStopPtt } : {})}
          {...(onCancelVoice ? { onCancelVoice } : {})}
          {...(onToggleVoiceOutput ? { onToggleVoiceOutput } : {})}
        />

        <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs text-[var(--text-secondary)]">
          <div className="font-semibold text-[var(--text-primary)]">Session & Boundary Notice</div>
          <p className="mt-1.5 leading-relaxed text-[var(--text-muted)]">
            {serviceMode === 'live-backend'
              ? 'Phase 5 conversations stay in temporary session memory only and clear on close. Push-to-Talk microphone audio is sent transiently to Gemini for transcription when triggered and never written to disk; replies speak locally via Windows OneCore.'
              : 'Phase 3 preview chat messages are stored only in temporary memory and cleared on close. They are never sent to Gemini or saved as real history.'}
          </p>
        </div>
      </aside>

      <ConfirmDialog
        open={confirmClearOpen}
        title="Clear conversation?"
        description="This removes all messages from the current temporary chat session."
        confirmLabel="Clear Conversation"
        onConfirm={() => {
          setConfirmClearOpen(false);
          onClearConversation();
        }}
        onCancel={() => {
          setConfirmClearOpen(false);
        }}
      />
    </div>
  );
}
