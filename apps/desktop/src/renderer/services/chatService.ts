import type { ChatCitationItem, ChatTurnInput } from '@shared/contracts';
import { desktopBridge } from './desktopBridge';

export interface ChatResponsePayload {
  content: string;
  isSimulated: boolean;
  providerLabel: string;
  provider?: string;
  model?: string;
  finishReason?: string | null;
  citations?: ChatCitationItem[];
  attributionMode?: 'context_provided';
}

export interface ChatStreamHandlers {
  requestId?: string;
  history?: ChatTurnInput[];
  signal?: AbortSignal;
  onDelta?: (delta: string) => void;
}

export class ChatStreamError extends Error {
  public readonly code: string;
  public readonly retryable: boolean;
  public readonly partialContent: string;

  public constructor(
    message: string,
    options: { code: string; retryable: boolean; partialContent: string }
  ) {
    super(message);
    this.name = 'ChatStreamError';
    this.code = options.code;
    this.retryable = options.retryable;
    this.partialContent = options.partialContent;
  }
}

/**
 * Abstract assistant conversation service boundary.
 * MockSaarthiChatService supports offline UI tests; BackendSaarthiChatService
 * streams live responses through Electron Main -> Preload -> authenticated FastAPI.
 */
export interface ChatAssistantService {
  readonly serviceMode: 'mock-phase-3' | 'live-backend';
  sendMessage(prompt: string, signal?: AbortSignal): Promise<ChatResponsePayload>;
  streamMessage?(prompt: string, handlers: ChatStreamHandlers): Promise<ChatResponsePayload>;
}

const SIMULATED_REPLIES: Array<{ match: RegExp; reply: string }> = [
  {
    match: /hindi|hinglish|namaste|kaise|kya/i,
    reply:
      '[Simulated Phase 3 Preview] Namaste! Main Saarthi hoon — aapka Personal AI Operating Assistant. Abhi Phase 3 mein sirf Desktop UI aur mock chat preview active hai; real Hindi/Hinglish AI conversation Phase 4 mein connect hogi.',
  },
  {
    match: /task|automate|browser|file|memory/i,
    reply:
      '[Simulated Phase 3 Preview] Task planning, scoped workspace files, memory search, aur browser automation engines Phases 5–6 ke liye scheduled hain. Har sensitive action aapki explicit approval ke baad hi chalega.',
  },
];

export class MockSaarthiChatService implements ChatAssistantService {
  public readonly serviceMode = 'mock-phase-3' as const;
  private readonly delayMs: number;

  public constructor(delayMs = 260) {
    this.delayMs = delayMs;
  }

  public async sendMessage(prompt: string, signal?: AbortSignal): Promise<ChatResponsePayload> {
    const trimmed = prompt.trim();
    if (!trimmed) {
      throw new Error('Cannot send an empty prompt.');
    }

    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(resolve, this.delayMs);
      if (signal) {
        if (signal.aborted) {
          clearTimeout(timer);
          reject(new Error('Request cancelled.'));
          return;
        }
        signal.addEventListener(
          'abort',
          () => {
            clearTimeout(timer);
            reject(new Error('Request cancelled.'));
          },
          { once: true }
        );
      }
    });

    if (trimmed.toLowerCase() === '/simulate-error') {
      throw new Error(
        'Simulated error triggered by /simulate-error (Phase 3 mock error-state check).'
      );
    }

    const matched = SIMULATED_REPLIES.find((entry) => entry.match.test(trimmed));
    const reply =
      matched?.reply ??
      `[Simulated Phase 3 Preview] You wrote: "${trimmed}". Real Gemini API reasoning is not wired yet — this response comes from the isolated Phase 3 mock service.`;

    return {
      content: reply,
      isSimulated: true,
      providerLabel: 'Mock Service (Phase 3 UI Preview)',
      provider: 'mock',
      model: 'mock-phase-3',
    };
  }

  public async streamMessage(
    prompt: string,
    handlers: ChatStreamHandlers
  ): Promise<ChatResponsePayload> {
    const res = await this.sendMessage(prompt, handlers.signal);
    handlers.onDelta?.(res.content);
    return res;
  }
}

function generateRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `req_${crypto.randomUUID().replace(/-/g, '').slice(0, 16)}`;
  }
  return `req_${String(Date.now())}_${String(Math.random()).slice(2, 8)}`;
}

export class BackendSaarthiChatService implements ChatAssistantService {
  public readonly serviceMode = 'live-backend' as const;

  public async sendMessage(prompt: string, signal?: AbortSignal): Promise<ChatResponsePayload> {
    return this.streamMessage(prompt, signal ? { signal } : {});
  }

  public async streamMessage(
    prompt: string,
    handlers: ChatStreamHandlers
  ): Promise<ChatResponsePayload> {
    const trimmed = prompt.trim();
    if (!trimmed) {
      throw new ChatStreamError('Cannot send an empty prompt.', {
        code: 'invalid_request',
        retryable: false,
        partialContent: '',
      });
    }

    const requestId = handlers.requestId ?? generateRequestId();
    const signal = handlers.signal;

    if (signal?.aborted) {
      throw new ChatStreamError('Request cancelled.', {
        code: 'request_cancelled',
        retryable: false,
        partialContent: '',
      });
    }

    return new Promise<ChatResponsePayload>((resolve, reject) => {
      let accumulated = '';
      let stagedCitations: ChatCitationItem[] = [];
      let stagedAttributionMode: 'context_provided' | null = null;
      let settled = false;
      let unsubscribe: () => void = () => {};

      const cleanup = (): void => {
        unsubscribe();
        signal?.removeEventListener('abort', handleAbort);
      };

      const clearStagedCitations = (): void => {
        stagedCitations = [];
        stagedAttributionMode = null;
      };

      const finishResolve = (payload: ChatResponsePayload): void => {
        if (settled) {
          return;
        }
        settled = true;
        cleanup();
        clearStagedCitations();
        resolve(payload);
      };

      const finishReject = (error: ChatStreamError): void => {
        if (settled) {
          return;
        }
        settled = true;
        cleanup();
        clearStagedCitations();
        reject(error);
      };

      const handleAbort = (): void => {
        clearStagedCitations();
        void desktopBridge.cancelChatStream(requestId);
        finishReject(
          new ChatStreamError('Generation cancelled by user.', {
            code: 'request_cancelled',
            retryable: false,
            partialContent: accumulated,
          })
        );
      };

      unsubscribe = desktopBridge.onChatStreamEvent((event) => {
        if (event.requestId !== requestId) {
          return;
        }
        if (event.type === 'delta') {
          accumulated += event.delta;
          handlers.onDelta?.(event.delta);
          return;
        }
        if (event.type === 'citations') {
          if (signal?.aborted || settled) {
            return;
          }
          stagedCitations = event.citations.slice(0, 5);
          stagedAttributionMode = event.attributionMode;
          return;
        }
        if (event.type === 'complete') {
          const finalCitations = stagedCitations;
          const finalMode = stagedAttributionMode;
          finishResolve({
            content: accumulated,
            isSimulated: event.provider === 'mock',
            providerLabel:
              event.provider === 'mock'
                ? `Mock Backend (${event.model})`
                : `Gemini (${event.model})`,
            provider: event.provider,
            model: event.model,
            finishReason: event.finishReason,
            ...(finalCitations.length > 0
              ? {
                  citations: finalCitations,
                  attributionMode: finalMode ?? 'context_provided',
                }
              : {}),
          });
          return;
        }
        clearStagedCitations();
        finishReject(
          new ChatStreamError(event.message, {
            code: event.code,
            retryable: event.retryable,
            partialContent: accumulated,
          })
        );
      });

      signal?.addEventListener('abort', handleAbort, { once: true });

      void desktopBridge
        .startChatStream({
          requestId,
          message: trimmed,
          history: handlers.history ?? [],
        })
        .catch((err: unknown) => {
          const msg = err instanceof Error ? err.message : 'Unable to start AI response stream.';
          finishReject(
            new ChatStreamError(msg, {
              code: 'sidecar_unavailable',
              retryable: true,
              partialContent: accumulated,
            })
          );
        });
    });
  }
}

export function createDefaultChatService(): ChatAssistantService {
  if (desktopBridge.isElectronAvailable()) {
    return new BackendSaarthiChatService();
  }
  return new MockSaarthiChatService();
}

export const defaultChatService: ChatAssistantService = createDefaultChatService();
