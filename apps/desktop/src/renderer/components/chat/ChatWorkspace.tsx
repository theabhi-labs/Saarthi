import { useState, type ReactElement } from 'react';
import { AlertCircle, RefreshCw, Trash2, X } from 'lucide-react';
import type { AiProviderStatusPayload, SidecarStatusPayload } from '@shared/contracts';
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
}: ChatWorkspaceProps): ReactElement {
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);
  const badge = getProviderBadge(serviceMode, aiStatus, sidecarStatus);
  const isBusy = isThinking || isStreaming;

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

        <ChatComposer
          disabled={isBusy}
          onSend={onSendMessage}
          {...(onCancelGeneration ? { onCancel: onCancelGeneration } : {})}
        />
      </section>

      <aside className="space-y-4">
        <VoiceUiPanel
          state={voiceVisualState}
          reducedMotion={reducedMotion}
          onSelectState={onSelectVoiceState}
        />

        <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs text-[var(--text-secondary)]">
          <div className="font-semibold text-[var(--text-primary)]">Session & Boundary Notice</div>
          <p className="mt-1.5 leading-relaxed text-[var(--text-muted)]">
            {serviceMode === 'live-backend'
              ? 'Phase 4 conversations stay in temporary session memory only and clear on close. Prompts travel via Electron Main to the authenticated Python sidecar and Gemini; no SQLite history or tools are active yet.'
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
