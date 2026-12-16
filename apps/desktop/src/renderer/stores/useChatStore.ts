import { create } from 'zustand';
import type { ChatTurnInput } from '@shared/contracts';
import {
  ChatStreamError,
  createDefaultChatService,
  type ChatAssistantService,
} from '@renderer/services/chatService';
import type { ChatErrorState, ChatMessage } from '@renderer/types/ui';

let activeAbortController: AbortController | null = null;
let injectedService: ChatAssistantService | null = null;

function getChatService(): ChatAssistantService {
  if (injectedService !== null) {
    return injectedService;
  }
  return createDefaultChatService();
}

export function setChatServiceForTesting(service: ChatAssistantService | null): void {
  injectedService = service;
}

interface ChatState {
  messages: ChatMessage[];
  isThinking: boolean;
  isStreaming: boolean;
  error: ChatErrorState | null;
  getServiceMode: () => 'mock-phase-3' | 'live-backend';
  sendMessage: (prompt: string) => Promise<void>;
  cancelGeneration: () => void;
  retryLastPrompt: () => Promise<void>;
  clearConversation: () => void;
  dismissError: () => void;
}

function createId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `msg-${String(Date.now())}-${String(Math.random()).slice(2, 8)}`;
}

export const useChatStore = create<ChatState>((set, get) => ({
  messages: [],
  isThinking: false,
  isStreaming: false,
  error: null,

  getServiceMode: () => getChatService().serviceMode,

  sendMessage: async (prompt: string) => {
    const trimmed = prompt.trim();
    if (!trimmed || get().isThinking || get().isStreaming) {
      return;
    }

    const service = getChatService();
    const priorHistory: ChatTurnInput[] = get()
      .messages.filter((m) => !m.isStreaming && m.content.trim().length > 0)
      .map((m) => ({
        role: m.role,
        content: m.content,
      }));

    const userMsg: ChatMessage = {
      id: createId(),
      role: 'user',
      content: trimmed,
      timestamp: new Date().toISOString(),
      isSimulated: false,
    };

    const assistantMsgId = createId();

    if (activeAbortController) {
      activeAbortController.abort();
    }
    const controller = new AbortController();
    activeAbortController = controller;

    set((state) => ({
      messages: [...state.messages, userMsg],
      isThinking: true,
      isStreaming: false,
      error: null,
    }));

    const appendDelta = (delta: string): void => {
      if (controller.signal.aborted || !delta) {
        return;
      }
      const hasMessage = get().messages.some((m) => m.id === assistantMsgId);
      if (!hasMessage) {
        const streamingMsg: ChatMessage = {
          id: assistantMsgId,
          role: 'assistant',
          content: delta,
          timestamp: new Date().toISOString(),
          isSimulated: service.serviceMode === 'mock-phase-3',
          isStreaming: true,
        };
        set((state) => ({
          messages: [...state.messages, streamingMsg],
          isThinking: false,
          isStreaming: true,
        }));
      } else {
        set((state) => ({
          messages: state.messages.map((m) =>
            m.id === assistantMsgId ? { ...m, content: `${m.content}${delta}` } : m
          ),
        }));
      }
    };

    try {
      const reply = service.streamMessage
        ? await service.streamMessage(trimmed, {
            history: priorHistory,
            signal: controller.signal,
            onDelta: appendDelta,
          })
        : await service.sendMessage(trimmed, controller.signal);

      if (controller.signal.aborted) {
        return;
      }

      if (!get().messages.some((m) => m.id === assistantMsgId)) {
        const assistantMsg: ChatMessage = {
          id: assistantMsgId,
          role: 'assistant',
          content: reply.content,
          timestamp: new Date().toISOString(),
          isSimulated: reply.isSimulated,
          ...(reply.provider ? { provider: reply.provider } : {}),
          ...(reply.model ? { model: reply.model } : {}),
          isStreaming: false,
        };
        set((state) => ({
          messages: [...state.messages, assistantMsg],
          isThinking: false,
          isStreaming: false,
        }));
      } else {
        set((state) => ({
          messages: state.messages.map((m) =>
            m.id === assistantMsgId
              ? {
                  ...m,
                  content: reply.content || m.content,
                  isSimulated: reply.isSimulated,
                  ...(reply.provider ? { provider: reply.provider } : {}),
                  ...(reply.model ? { model: reply.model } : {}),
                  isStreaming: false,
                }
              : m
          ),
          isThinking: false,
          isStreaming: false,
        }));
      }
    } catch (err) {
      if (controller.signal.aborted) {
        set((state) => ({
          messages: state.messages.map((m) =>
            m.id === assistantMsgId ? { ...m, isStreaming: false, isPartial: true } : m
          ),
          isThinking: false,
          isStreaming: false,
        }));
        return;
      }

      const streamErr = err instanceof ChatStreamError ? err : null;
      const message =
        err instanceof Error ? err.message : 'Unexpected failure while generating AI response.';
      const retryable = streamErr ? streamErr.retryable : true;

      set((state) => ({
        messages: state.messages.some((m) => m.id === assistantMsgId)
          ? state.messages.map((m) =>
              m.id === assistantMsgId ? { ...m, isStreaming: false, isPartial: true } : m
            )
          : state.messages,
        isThinking: false,
        isStreaming: false,
        error: {
          message,
          retryable,
          lastPrompt: trimmed,
          ...(streamErr ? { code: streamErr.code } : {}),
        },
      }));
    } finally {
      if (activeAbortController === controller) {
        activeAbortController = null;
      }
    }
  },

  cancelGeneration: () => {
    if (activeAbortController) {
      activeAbortController.abort();
      activeAbortController = null;
    }
    set((state) => ({
      messages: state.messages.map((m) =>
        m.isStreaming ? { ...m, isStreaming: false, isPartial: true } : m
      ),
      isThinking: false,
      isStreaming: false,
    }));
  },

  retryLastPrompt: async () => {
    const lastPrompt = get().error?.lastPrompt;
    if (!lastPrompt) {
      return;
    }
    await get().sendMessage(lastPrompt);
  },

  clearConversation: () => {
    if (activeAbortController) {
      activeAbortController.abort();
      activeAbortController = null;
    }
    set({ messages: [], isThinking: false, isStreaming: false, error: null });
  },

  dismissError: () => {
    set({ error: null });
  },
}));
