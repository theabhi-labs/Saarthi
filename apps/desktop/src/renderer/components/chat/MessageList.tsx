import { useEffect, useRef, type ReactElement } from 'react';
import { Bot, Loader2 } from 'lucide-react';
import type { ChatMessage } from '@renderer/types/ui';
import { EmptyState } from '@renderer/components/common/EmptyState';
import { MessageBubble } from './MessageBubble';

interface MessageListProps {
  messages: ChatMessage[];
  isThinking: boolean;
  isStreaming?: boolean;
  serviceMode?: 'mock-phase-3' | 'live-backend';
  onSelectSuggestion: (prompt: string) => void;
}

const MOCK_STARTER_PROMPTS = [
  'Namaste Saarthi, introduce yourself.',
  'How will tasks and approvals work in Phase 6?',
  '/simulate-error',
];

const LIVE_STARTER_PROMPTS = [
  'Namaste Saarthi, explain what you can help with today.',
  'Hinglish mein mujhe ek focused study plan bana kar do.',
  'Compare synchronous vs streaming responses in FastAPI cleanly.',
];

export function MessageList({
  messages,
  isThinking,
  isStreaming = false,
  serviceMode = 'mock-phase-3',
  onSelectSuggestion,
}: MessageListProps): ReactElement {
  const endRef = useRef<HTMLDivElement | null>(null);
  const lastContent = messages[messages.length - 1]?.content ?? '';

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length, lastContent, isThinking, isStreaming]);

  const starters = serviceMode === 'live-backend' ? LIVE_STARTER_PROMPTS : MOCK_STARTER_PROMPTS;

  if (messages.length === 0 && !isThinking) {
    return (
      <div className="flex flex-1 items-center justify-center p-4">
        <EmptyState
          icon={<Bot className="h-6 w-6" aria-hidden="true" />}
          title={
            serviceMode === 'live-backend'
              ? 'Start a Conversation with Saarthi'
              : 'Start a Phase 3 Preview Conversation'
          }
          description={
            serviceMode === 'live-backend'
              ? 'Ask in English, Hindi, or Hinglish. Responses stream through Electron Main from the authenticated Python AI sidecar (temporary session memory only).'
              : 'Messages here are handled by an isolated local mock service (no Gemini API calls and no disk persistence).'
          }
          action={
            <div className="flex flex-wrap justify-center gap-2">
              {starters.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => {
                    onSelectSuggestion(prompt);
                  }}
                  className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                >
                  {prompt}
                </button>
              ))}
            </div>
          }
        />
      </div>
    );
  }

  return (
    <div
      className="flex-1 space-y-4 overflow-y-auto p-4 sm:p-5"
      role="log"
      aria-live="polite"
      aria-label="Conversation messages"
    >
      {messages.map((msg) => (
        <MessageBubble key={msg.id} message={msg} />
      ))}

      {isThinking ? (
        <div
          className="flex items-center gap-2.5 text-xs text-[var(--text-secondary)]"
          role="status"
          aria-live="polite"
        >
          <Loader2 className="h-4 w-4 animate-spin text-[var(--accent-cyan)]" aria-hidden="true" />
          <span>
            {serviceMode === 'live-backend'
              ? 'Saarthi is thinking...'
              : 'Saarthi mock service is thinking...'}
          </span>
        </div>
      ) : null}

      <div ref={endRef} />
    </div>
  );
}
