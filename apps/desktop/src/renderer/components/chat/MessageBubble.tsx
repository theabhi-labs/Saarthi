import type { ReactElement } from 'react';
import { Bot, User } from 'lucide-react';
import type { ChatMessage } from '@renderer/types/ui';

interface MessageBubbleProps {
  message: ChatMessage;
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return '';
  }
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function MessageBubble({ message }: MessageBubbleProps): ReactElement {
  const isUser = message.role === 'user';

  return (
    <article
      className={`flex gap-3 ${isUser ? 'flex-row-reverse' : 'flex-row'}`}
      aria-label={isUser ? 'User message' : 'Saarthi message'}
    >
      <div
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border ${
          isUser
            ? 'border-blue-500/40 bg-blue-600/20 text-blue-300'
            : 'border-[var(--border-strong)] bg-[var(--accent-soft)] text-[var(--accent-cyan)]'
        }`}
      >
        {isUser ? (
          <User className="h-4 w-4" aria-hidden="true" />
        ) : (
          <Bot className="h-4 w-4" aria-hidden="true" />
        )}
      </div>

      <div
        className={`max-w-[80%] rounded-2xl border px-4 py-3 text-sm leading-relaxed ${
          isUser
            ? 'border-blue-500/30 bg-blue-600/15 text-[var(--text-primary)]'
            : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]'
        }`}
      >
        <div className="mb-1 flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
          <span className="font-semibold text-[var(--text-secondary)]">
            {isUser ? 'You' : 'Saarthi'}
          </span>
          {message.isSimulated ? (
            <span className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px]">
              Simulated
            </span>
          ) : message.model ? (
            <span className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px]">
              {message.model}
            </span>
          ) : null}
          {message.isStreaming ? (
            <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] text-cyan-300">
              Streaming
            </span>
          ) : message.isPartial ? (
            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
              Partial
            </span>
          ) : null}
          <time dateTime={message.timestamp}>{formatTime(message.timestamp)}</time>
        </div>
        <p className="whitespace-pre-wrap">{message.content}</p>
      </div>
    </article>
  );
}
