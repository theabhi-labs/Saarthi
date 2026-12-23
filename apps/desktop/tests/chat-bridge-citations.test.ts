import http from 'node:http';
import { createElement } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MainChatBridge } from '@main/chatBridge';
import { createMainSessionIdentity } from '@main/sessionIdentity';
import { App } from '@renderer/App';
import { BackendSaarthiChatService, ChatStreamError } from '@renderer/services/chatService';
import { useAppStore } from '@renderer/stores/useAppStore';
import { setChatServiceForTesting, useChatStore } from '@renderer/stores/useChatStore';
import {
  DEFAULT_UI_PREFERENCES,
  IPC_CHANNELS,
  type ChatCitationItem,
  type ChatStreamEvent,
  type SaarthiDesktopApi,
} from '@shared/contracts';

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

function makeWireCitation(
  idx: number,
  extra: Record<string, unknown> = {}
): Record<string, unknown> {
  return {
    schema_version: 1,
    citation_id: `cit_${String(idx)}_abcd1234ef`,
    order_index: idx,
    category: idx === 0 ? 'preference' : 'project_context',
    label: idx === 0 ? 'Preference' : 'Project Context',
    updated_at: '2026-12-20T05:00:00.000000Z',
    pinned: idx === 0,
    ...extra,
  };
}

async function startMockSseServer(
  handler: (req: http.IncomingMessage, res: http.ServerResponse) => void
): Promise<{
  port: number;
  close: () => Promise<void>;
}> {
  const server = http.createServer(handler);
  await new Promise<void>((resolve) => {
    server.listen(0, '127.0.0.1', resolve);
  });
  const addr = server.address();
  const port = typeof addr === 'object' && addr !== null ? addr.port : 0;
  return {
    port,
    close: async () => {
      server.closeAllConnections();
      await new Promise<void>((resolve) => {
        server.close(() => {
          resolve();
        });
      });
    },
  };
}

function collectStreamEvents(
  bridge: MainChatBridge,
  requestId: string
): {
  events: ChatStreamEvent[];
  done: Promise<ChatStreamEvent[]>;
} {
  const events: ChatStreamEvent[] = [];
  let resolveDone: (ev: ChatStreamEvent[]) => void = () => {};
  const done = new Promise<ChatStreamEvent[]>((resolve) => {
    resolveDone = resolve;
  });

  bridge.startStream(
    { requestId, message: 'Test prompt', history: [] },
    {
      isDestroyed: () => false,
      send: (channel, data) => {
        if (channel !== IPC_CHANNELS.CHAT_STREAM_EVENT) {
          return;
        }
        const evt = data as ChatStreamEvent;
        events.push(evt);
        if (evt.type === 'complete' || evt.type === 'error') {
          queueMicrotask(() => {
            resolveDone(events);
          });
        }
      },
    }
  );

  return { events, done };
}

describe('Phase 6 Stage 6.4.4 MainChatBridge SSE Citations & Guard Suite', () => {
  it('parses delta -> citations -> complete in strict order and preserves split UTF-8 multi-byte chunks', async () => {
    const devanagariText = 'नमस्ते सारथी 🚀';
    const part1Buf = Buffer.from(`event: delta\ndata: {"request_id":"req_utf8","delta":"`, 'utf-8');
    const textBytes = Buffer.from(devanagariText, 'utf-8');
    // Split directly inside a 3-byte Devanagari codepoint
    const splitA = textBytes.subarray(0, 4);
    const splitB = textBytes.subarray(4);
    const restDelta = Buffer.from('"}\n\n', 'utf-8');

    const srv = await startMockSseServer((_req, res) => {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' });
      res.write(part1Buf);
      res.write(splitA);
      setTimeout(() => {
        res.write(splitB);
        res.write(restDelta);
        // CRLF + multiline data frame for citations
        const citJson = JSON.stringify({
          event_type: 'citations',
          request_id: 'req_utf8',
          schema_version: 1,
          attribution_mode: 'context_provided',
          citations: [makeWireCitation(0), makeWireCitation(1)],
        });
        const splitIdx = citJson.indexOf(',"citations"');
        res.write(
          `event: citations\r\ndata: ${citJson.slice(0, splitIdx)}\r\ndata: ${citJson.slice(splitIdx)}\r\n\r\n`
        );
      }, 15);
      setTimeout(() => {
        res.write(
          'event: complete\r\ndata: {"request_id":"req_utf8","provider":"mock","model":"mock-v1"}\r\n\r\n'
        );
        // Trailing post-terminal event MUST be ignored
        res.write('event: citations\ndata: {"request_id":"req_utf8"}\n\n');
        res.end();
      }, 30);
    });

    try {
      const bridge = new MainChatBridge(
        () => ({ port: srv.port, token: 'a'.repeat(64) }),
        createMainSessionIdentity()
      );
      const { events, done } = collectStreamEvents(bridge, 'req_utf8');
      const finalEvents = await done;
      expect(events.map((e) => e.type)).toEqual(['delta', 'citations', 'complete']);
      const deltaEvt = finalEvents[0];
      expect(deltaEvt?.type === 'delta' ? deltaEvt.delta : '').toBe(devanagariText);
      const citEvt = finalEvents[1];
      expect(citEvt?.type).toBe('citations');
      if (citEvt?.type === 'citations') {
        expect(citEvt.schemaVersion).toBe(1);
        expect(citEvt.attributionMode).toBe('context_provided');
        expect(citEvt.citations).toHaveLength(2);
        expect(citEvt.citations[0]?.pinned).toBe(true);
      }
      expect(bridge.getActiveStreamCount()).toBe(0);
    } finally {
      await srv.close();
    }
  });

  it('rejects frames exceeding exact 65536 UTF-8 byte budget with malformed_stream', async () => {
    // 25,000 3-byte chars = 75,000 UTF-8 bytes (< 65,536 UTF-16 string chars!)
    const bigDevanagari = 'क'.repeat(25_000);
    const srv = await startMockSseServer((_req, res) => {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' });
      res.write(`event: delta\ndata: {"request_id":"req_bytecap","delta":"${bigDevanagari}"`);
    });

    try {
      const bridge = new MainChatBridge(
        () => ({ port: srv.port, token: 'a'.repeat(64) }),
        createMainSessionIdentity()
      );
      const { done } = collectStreamEvents(bridge, 'req_bytecap');
      const events = await done;
      expect(events).toHaveLength(1);
      expect(events[0]?.type).toBe('error');
      if (events[0]?.type === 'error') {
        expect(events[0].code).toBe('malformed_stream');
      }
    } finally {
      await srv.close();
    }
  });

  it('rejects duplicate citations, wrong request_id, delta after citations, and extra secret fields', async () => {
    const scenarios: Array<{ name: string; reqId: string; rawSse: string }> = [
      {
        name: 'duplicate citations',
        reqId: 'req_dup_cit',
        rawSse:
          `event: citations\ndata: ${JSON.stringify({
            request_id: 'req_dup_cit',
            schema_version: 1,
            attribution_mode: 'context_provided',
            citations: [makeWireCitation(0)],
          })}\n\n` +
          `event: citations\ndata: ${JSON.stringify({
            request_id: 'req_dup_cit',
            schema_version: 1,
            attribution_mode: 'context_provided',
            citations: [makeWireCitation(0)],
          })}\n\n`,
      },
      {
        name: 'mismatched request_id',
        reqId: 'req_wrong_id',
        rawSse: 'event: delta\ndata: {"request_id":"req_OTHER","delta":"Hi"}\n\n',
      },
      {
        name: 'delta after citations',
        reqId: 'req_delta_after',
        rawSse:
          `event: citations\ndata: ${JSON.stringify({
            request_id: 'req_delta_after',
            schema_version: 1,
            attribution_mode: 'context_provided',
            citations: [makeWireCitation(0)],
          })}\n\n` + 'event: delta\ndata: {"request_id":"req_delta_after","delta":"Late"}\n\n',
      },
      {
        name: 'leaked memory_id in citation DTO',
        reqId: 'req_leak_dto',
        rawSse: `event: citations\ndata: ${JSON.stringify({
          request_id: 'req_leak_dto',
          schema_version: 1,
          attribution_mode: 'context_provided',
          citations: [makeWireCitation(0, { memory_id: 'mem_secret_123' })],
        })}\n\n`,
      },
      {
        name: 'too many citations (>5)',
        reqId: 'req_too_many',
        rawSse: `event: citations\ndata: ${JSON.stringify({
          request_id: 'req_too_many',
          schema_version: 1,
          attribution_mode: 'context_provided',
          citations: [0, 1, 2, 3, 4, 5].map((i) => makeWireCitation(i)),
        })}\n\n`,
      },
      {
        name: 'complete missing request_id',
        reqId: 'req_comp_missing',
        rawSse: 'event: complete\ndata: {"provider":"mock","model":"mock-v1"}\n\n',
      },
      {
        name: 'complete non-string request_id',
        reqId: 'req_comp_non_str',
        rawSse:
          'event: complete\ndata: {"request_id":12345,"provider":"mock","model":"mock-v1"}\n\n',
      },
      {
        name: 'complete mismatched request_id',
        reqId: 'req_comp_wrong',
        rawSse:
          'event: complete\ndata: {"request_id":"req_OTHER","provider":"mock","model":"mock-v1"}\n\n',
      },
      {
        name: 'error missing request_id',
        reqId: 'req_err_missing',
        rawSse: 'event: error\ndata: {"code":"provider_unavailable","message":"fail"}\n\n',
      },
      {
        name: 'error non-string request_id',
        reqId: 'req_err_non_str',
        rawSse:
          'event: error\ndata: {"request_id":null,"code":"provider_unavailable","message":"fail"}\n\n',
      },
      {
        name: 'error mismatched request_id',
        reqId: 'req_err_wrong',
        rawSse:
          'event: error\ndata: {"request_id":"req_OTHER","code":"provider_unavailable","message":"fail"}\n\n',
      },
    ];

    for (const sc of scenarios) {
      const srv = await startMockSseServer((_req, res) => {
        res.writeHead(200, { 'Content-Type': 'text/event-stream' });
        res.write(sc.rawSse);
        res.end();
      });
      try {
        const bridge = new MainChatBridge(
          () => ({ port: srv.port, token: 'a'.repeat(64) }),
          createMainSessionIdentity()
        );
        const { done } = collectStreamEvents(bridge, sc.reqId);
        const events = await done;
        const term = events.at(-1);
        expect(term?.type, `Scenario "${sc.name}" must terminate with error`).toBe('error');
        if (term?.type === 'error') {
          expect(term.code).toBe('malformed_stream');
        }
      } finally {
        await srv.close();
      }
    }
  });

  it('ignores late frames after user cancelStream()', async () => {
    const srv = await startMockSseServer((req, res) => {
      if (req.url === '/api/v1/chat/stream') {
        res.writeHead(200, { 'Content-Type': 'text/event-stream' });
        res.write('event: delta\ndata: {"request_id":"req_post_cancel","delta":"Hello"}\n\n');
        return;
      }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end('{"cancelled":true}');
    });

    try {
      const bridge = new MainChatBridge(
        () => ({ port: srv.port, token: 'a'.repeat(64) }),
        createMainSessionIdentity()
      );
      const { events } = collectStreamEvents(bridge, 'req_post_cancel');
      await new Promise((r) => setTimeout(r, 25));
      await bridge.cancelStream('req_post_cancel');
      expect(events.some((e) => e.type === 'citations')).toBe(false);
      expect(events.at(-1)).toMatchObject({ type: 'error', code: 'request_cancelled' });
    } finally {
      await srv.close();
    }
  });
});

function installStubPreload(
  emitSetup: (emit: (event: ChatStreamEvent) => void, requestId: string) => void
): { emitForLast: (event: ChatStreamEvent) => void } {
  const listeners = new Set<(event: ChatStreamEvent) => void>();
  let lastEmit: (event: ChatStreamEvent) => void = () => {};

  const emit = (evt: ChatStreamEvent): void => {
    for (const cb of listeners) {
      cb(evt);
    }
  };

  const stub: SaarthiDesktopApi = {
    phase: 'phase-5-voice-intelligence',
    app: {
      getInfo: () =>
        Promise.resolve({
          appName: 'Saarthi',
          appVersion: '0.2.0',
          platform: 'win32',
          totalRamGb: 8,
          systemReducedMotion: false,
        }),
    },
    ai: {
      getStatus: () =>
        Promise.resolve({
          provider: 'gemini',
          configured: true,
          ready: true,
          defaultModel: 'gemini-3.8-flash',
          status: 'ready',
          message: 'Ready',
        }),
    },
    chat: {
      startStream: (payload) => {
        lastEmit = emit;
        emitSetup(emit, payload.requestId);
        return Promise.resolve({ accepted: true, requestId: payload.requestId });
      },
      cancelStream: (requestId) => Promise.resolve({ cancelled: true, requestId }),
      onStreamEvent: (listener) => {
        listeners.add(listener);
        return () => {
          listeners.delete(listener);
        };
      },
    },
    preferences: {
      get: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true }),
      update: (patch) =>
        Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true, ...patch }),
    },
    onboarding: {
      complete: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true }),
      reset: () => Promise.resolve({ ...DEFAULT_UI_PREFERENCES, onboardingCompleted: false }),
    },
    system: {
      checkBackendHealth: () =>
        Promise.resolve({
          reachable: true,
          status: 'healthy',
          version: '0.2.0',
          checkedAt: '2026-12-20T05:00:00.000Z',
          message: 'Healthy',
        }),
      getSidecarStatus: () =>
        Promise.resolve({
          state: 'ready',
          restartCount: 0,
          lastError: null,
          startedAt: '2026-12-20T05:00:00.000Z',
          updatedAt: '2026-12-20T05:00:00.000Z',
        }),
      restartSidecar: () =>
        Promise.resolve({
          state: 'ready',
          restartCount: 1,
          lastError: null,
          startedAt: '2026-12-20T05:00:00.000Z',
          updatedAt: '2026-12-20T05:00:00.000Z',
        }),
      onSidecarStatus: () => () => {},
    },
    voice: {
      setCaptureIntent: (p) => Promise.resolve({ authorized: true, sessionId: p.sessionId }),
      getVoices: () =>
        Promise.resolve({
          provider: 'mock',
          voices: [],
          hindiAvailable: false,
          fallbackNotice: null,
        }),
      transcribe: (p) =>
        Promise.resolve({
          sessionId: p.sessionId,
          transcript: 'mock',
          languageDetected: 'en',
          provider: 'mock',
          model: 'mock',
          durationMs: p.durationMs,
        }),
      synthesize: (p) =>
        Promise.resolve({
          sessionId: p.sessionId,
          audioBase64: '',
          mimeType: 'audio/wav',
          voiceId: p.voiceId ?? 'mock',
          voiceName: 'Mock',
          voiceLanguage: 'en-US',
          provider: 'mock',
          fallbackUsed: false,
          fallbackReason: null,
        }),
      cancel: (sessionId) => Promise.resolve({ sessionId, cancelled: true }),
    },
    memory: {
      create: () => Promise.reject(new Error('Stub')),
      get: () => Promise.reject(new Error('Stub')),
      list: () => Promise.resolve({ items: [], page: 1, pageSize: 20, total: 0, totalPages: 0 }),
      update: () => Promise.reject(new Error('Stub')),
      delete: () => Promise.reject(new Error('Stub')),
      search: () => Promise.resolve({ query: '', items: [], totalReturned: 0 }),
      listProposals: () => Promise.resolve({ items: [], total: 0 }),
      approveProposal: () => Promise.reject(new Error('Stub')),
      dismissProposal: () => Promise.reject(new Error('Stub')),
    },
    windowControls: {
      minimize: () => Promise.resolve(),
      toggleMaximize: () => Promise.resolve(),
      close: () => Promise.resolve(),
    },
  };

  Object.defineProperty(window, 'saarthiDesktop', {
    value: stub,
    configurable: true,
    writable: true,
  });

  return {
    emitForLast: (evt) => {
      lastEmit(evt);
    },
  };
}

const SAMPLE_CIT: ChatCitationItem = {
  schemaVersion: 1,
  citationId: 'cit_0_99887766',
  orderIndex: 0,
  category: 'preference',
  label: 'Preference',
  updatedAt: '2026-12-20T05:00:00.000000Z',
  pinned: true,
};

describe('Phase 6 Stage 6.4.4 chatService, useChatStore & No-6.4.5-UI Boundary', () => {
  beforeEach(() => {
    setChatServiceForTesting(null);
    useChatStore.getState().clearConversation();
    useAppStore.setState({
      initialized: true,
      isHydrating: false,
      activeSection: 'assistant',
      activeSettingsTab: 'general',
      preferences: { ...DEFAULT_UI_PREFERENCES, onboardingCompleted: true },
    });
  });

  afterEach(() => {
    setChatServiceForTesting(null);
  });

  it('attaches citations ONLY on clean completion and strips staged citations on abort/error', async () => {
    installStubPreload((emit, requestId) => {
      queueMicrotask(() => {
        emit({ type: 'delta', requestId, delta: 'Answer text.' });
        emit({
          type: 'citations',
          requestId,
          schemaVersion: 1,
          attributionMode: 'context_provided',
          citations: [SAMPLE_CIT],
        });
        emit({
          type: 'complete',
          requestId,
          provider: 'mock',
          model: 'mock-v1',
          finishReason: 'stop',
          usage: null,
        });
      });
    });

    const svc = new BackendSaarthiChatService();
    setChatServiceForTesting(svc);
    await useChatStore.getState().sendMessage('Clean citation turn');
    const msgs = useChatStore.getState().messages;
    expect(msgs).toHaveLength(2);
    expect(msgs[1]?.citations).toEqual([SAMPLE_CIT]);
    expect(msgs[1]?.attributionMode).toBe('context_provided');

    // Now test contradictory error after staged citations -> MUST strip all citations
    useChatStore.getState().clearConversation();
    installStubPreload((emit, requestId) => {
      queueMicrotask(() => {
        emit({ type: 'delta', requestId, delta: 'Partial...' });
        emit({
          type: 'citations',
          requestId,
          schemaVersion: 1,
          attributionMode: 'context_provided',
          citations: [SAMPLE_CIT],
        });
        emit({
          type: 'error',
          requestId,
          code: 'network_interrupted',
          message: 'Interrupted cleanly',
          retryable: true,
        });
      });
    });
    setChatServiceForTesting(new BackendSaarthiChatService());
    await useChatStore.getState().sendMessage('Errored turn');
    const errMsgs = useChatStore.getState().messages;
    expect(errMsgs[1]?.isPartial).toBe(true);
    expect(errMsgs[1]?.citations).toBeUndefined();
    expect(errMsgs[1]?.attributionMode).toBeUndefined();

    // Direct chatService abort after citations -> rejects & does NOT resolve citations
    const abortCtrl = new AbortController();
    installStubPreload((emit, requestId) => {
      queueMicrotask(() => {
        emit({ type: 'delta', requestId, delta: 'Half' });
        emit({
          type: 'citations',
          requestId,
          schemaVersion: 1,
          attributionMode: 'context_provided',
          citations: [SAMPLE_CIT],
        });
        abortCtrl.abort();
        emit({
          type: 'complete',
          requestId,
          provider: 'mock',
          model: 'mock-v1',
          finishReason: 'stop',
          usage: null,
        });
      });
    });
    await expect(
      new BackendSaarthiChatService().streamMessage('Abort mid turn', {
        signal: abortCtrl.signal,
      })
    ).rejects.toBeInstanceOf(ChatStreamError);
  });

  it('does NOT render visible Stage 6.4.5 citation chips or Memory Inspector UI in Stage 6.4.4', async () => {
    installStubPreload((emit, requestId) => {
      queueMicrotask(() => {
        emit({ type: 'delta', requestId, delta: 'Visible clean answer without 6.4.5 chips.' });
        emit({
          type: 'citations',
          requestId,
          schemaVersion: 1,
          attributionMode: 'context_provided',
          citations: [SAMPLE_CIT],
        });
        emit({
          type: 'complete',
          requestId,
          provider: 'mock',
          model: 'mock-v1',
          finishReason: 'stop',
          usage: null,
        });
      });
    });
    setChatServiceForTesting(new BackendSaarthiChatService());
    await useChatStore.getState().sendMessage('Check Stage 6.4.5 boundary');
    render(createElement(App));
    await waitFor(() => {
      expect(screen.getByText('Visible clean answer without 6.4.5 chips.')).toBeTruthy();
    });
    expect(screen.queryByText(/cit_0_99887766/i)).toBeNull();
    expect(screen.queryByText(/context_provided/i)).toBeNull();
  });
});
