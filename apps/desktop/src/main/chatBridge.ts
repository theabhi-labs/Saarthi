import http from 'node:http';
import { StringDecoder } from 'node:string_decoder';
import type { WebContents } from 'electron';
import {
  IPC_CHANNELS,
  type AiProviderStatusPayload,
  type AiStatusCode,
  type ChatCancelAck,
  type ChatCitationItem,
  type ChatStreamAck,
  type ChatStreamEvent,
  type ChatStreamRequestPayload,
  type ChatUsagePayload,
} from '../shared/contracts';
import type { SidecarConnectionConfig } from './sidecar';
import { assertValidMainSessionId, type MainSessionIdentity } from './sessionIdentity';

const MAX_SSE_BUFFER_BYTES = 65_536;
const MAX_CITATIONS_PER_TURN = 5;
const ALLOWED_CITATION_ITEM_KEYS = new Set([
  'schema_version',
  'citation_id',
  'order_index',
  'category',
  'label',
  'updated_at',
  'pinned',
]);

interface RawAiStatusResponse {
  provider?: unknown;
  configured?: unknown;
  ready?: unknown;
  default_model?: unknown;
  status?: unknown;
  message?: unknown;
}

interface ActiveStreamEntry {
  controller: AbortController;
  request: http.ClientRequest;
  cancelledByUser: boolean;
  cancelTerminal: () => void;
}

function normalizeAiStatusCode(raw: unknown): AiStatusCode {
  switch (raw) {
    case 'ready':
    case 'mock_mode':
    case 'missing_credentials':
    case 'invalid_credentials':
    case 'sidecar_unavailable':
      return raw;
    default:
      return 'error';
  }
}

function safeParseJson(raw: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
    return null;
  } catch {
    return null;
  }
}

function parseUsage(raw: unknown): ChatUsagePayload | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const asNumOrNull = (val: unknown): number | null =>
    typeof val === 'number' && Number.isFinite(val) ? val : null;
  return {
    inputTokens: asNumOrNull(obj['input_tokens']),
    outputTokens: asNumOrNull(obj['output_tokens']),
    totalTokens: asNumOrNull(obj['total_tokens']),
  };
}

function parseCitationsPayload(
  parsed: Record<string, unknown>,
  expectedRequestId: string
): ChatCitationItem[] | null {
  if (parsed['event_type'] !== undefined && parsed['event_type'] !== 'citations') {
    return null;
  }
  if (parsed['request_id'] !== expectedRequestId) {
    return null;
  }
  if (parsed['schema_version'] !== 1) {
    return null;
  }
  if (parsed['attribution_mode'] !== 'context_provided') {
    return null;
  }
  const rawList = parsed['citations'];
  if (!Array.isArray(rawList) || rawList.length === 0 || rawList.length > MAX_CITATIONS_PER_TURN) {
    return null;
  }

  const out: ChatCitationItem[] = [];
  const seenIds = new Set<string>();
  const seenOrders = new Set<number>();

  for (const item of rawList) {
    if (typeof item !== 'object' || item === null || Array.isArray(item)) {
      return null;
    }
    const rec = item as Record<string, unknown>;
    for (const key of Object.keys(rec)) {
      if (!ALLOWED_CITATION_ITEM_KEYS.has(key)) {
        return null;
      }
    }
    if (rec['schema_version'] !== 1) {
      return null;
    }
    const citationId = rec['citation_id'];
    const orderIndex = rec['order_index'];
    const category = rec['category'];
    const label = rec['label'];
    const updatedAt = rec['updated_at'];
    const pinned = rec['pinned'];

    if (
      typeof citationId !== 'string' ||
      !/^[A-Za-z0-9_-]{4,64}$/.test(citationId) ||
      seenIds.has(citationId)
    ) {
      return null;
    }
    if (
      typeof orderIndex !== 'number' ||
      !Number.isInteger(orderIndex) ||
      orderIndex < 0 ||
      orderIndex >= MAX_CITATIONS_PER_TURN ||
      seenOrders.has(orderIndex)
    ) {
      return null;
    }
    if (typeof category !== 'string' || category.length < 1 || category.length > 32) {
      return null;
    }
    if (typeof label !== 'string' || label.length < 1 || label.length > 32) {
      return null;
    }
    if (typeof updatedAt !== 'string' || updatedAt.length < 1 || updatedAt.length > 64) {
      return null;
    }
    if (typeof pinned !== 'boolean') {
      return null;
    }

    seenIds.add(citationId);
    seenOrders.add(orderIndex);
    out.push({
      schemaVersion: 1,
      citationId,
      orderIndex,
      category,
      label,
      updatedAt,
      pinned,
    });
  }

  return out;
}

/**
 * Mediates authenticated HTTP and SSE chat traffic between Electron Main and FastAPI.
 * Holds connection credentials inside Main only; sends safe ChatStreamEvent payloads to Renderer.
 */
export class MainChatBridge {
  private readonly getConnection: () => SidecarConnectionConfig | null;
  private readonly mainSessionId: string;
  private readonly activeStreams = new Map<string, ActiveStreamEntry>();

  public constructor(
    getConnection: () => SidecarConnectionConfig | null,
    sessionIdentity: MainSessionIdentity
  ) {
    this.getConnection = getConnection;
    this.mainSessionId = assertValidMainSessionId(sessionIdentity.sessionId);
  }

  public getMainSessionId(): string {
    return this.mainSessionId;
  }

  public getActiveStreamCount(): number {
    return this.activeStreams.size;
  }

  public async getAiStatus(): Promise<AiProviderStatusPayload> {
    const conn = this.getConnection();
    if (!conn) {
      return {
        provider: 'unavailable',
        configured: false,
        ready: false,
        defaultModel: 'unavailable',
        status: 'sidecar_unavailable',
        message: 'Local Python AI sidecar is not ready yet.',
      };
    }

    return new Promise<AiProviderStatusPayload>((resolve) => {
      const req = http.get(
        {
          hostname: '127.0.0.1',
          port: conn.port,
          path: '/api/v1/ai/status',
          agent: false,
          timeout: 3000,
          headers: {
            Authorization: `Bearer ${conn.token}`,
            'X-Saarthi-Session-Id': this.mainSessionId,
            Accept: 'application/json',
            Connection: 'close',
          },
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (chunk: Buffer) => chunks.push(chunk));
          res.on('end', () => {
            if (res.statusCode === 401 || res.statusCode === 403) {
              resolve({
                provider: 'unavailable',
                configured: false,
                ready: false,
                defaultModel: 'unavailable',
                status: 'error',
                message: 'Main-to-backend authentication was rejected.',
              });
              return;
            }
            if (res.statusCode !== 200) {
              resolve({
                provider: 'unavailable',
                configured: false,
                ready: false,
                defaultModel: 'unavailable',
                status: 'error',
                message: `AI status check failed (HTTP ${String(res.statusCode ?? 'unknown')}).`,
              });
              return;
            }
            const parsed = safeParseJson(
              Buffer.concat(chunks).toString('utf-8')
            ) as RawAiStatusResponse | null;
            if (!parsed) {
              resolve({
                provider: 'unavailable',
                configured: false,
                ready: false,
                defaultModel: 'unavailable',
                status: 'error',
                message: 'AI status endpoint returned invalid JSON.',
              });
              return;
            }
            resolve({
              provider: typeof parsed.provider === 'string' ? parsed.provider : 'unknown',
              configured: Boolean(parsed.configured),
              ready: Boolean(parsed.ready),
              defaultModel:
                typeof parsed.default_model === 'string' ? parsed.default_model : 'unknown',
              status: normalizeAiStatusCode(parsed.status),
              message:
                typeof parsed.message === 'string'
                  ? parsed.message
                  : 'AI provider status retrieved.',
            });
          });
        }
      );

      req.on('timeout', () => {
        req.destroy();
        resolve({
          provider: 'unavailable',
          configured: false,
          ready: false,
          defaultModel: 'unavailable',
          status: 'sidecar_unavailable',
          message: 'Timed out querying local AI provider status.',
        });
      });

      req.on('error', () => {
        resolve({
          provider: 'unavailable',
          configured: false,
          ready: false,
          defaultModel: 'unavailable',
          status: 'sidecar_unavailable',
          message: 'Could not reach the local Python AI sidecar.',
        });
      });
    });
  }

  public startStream(
    payload: ChatStreamRequestPayload,
    targetContents: Pick<WebContents, 'isDestroyed' | 'send'>
  ): ChatStreamAck {
    if (this.activeStreams.has(payload.requestId)) {
      throw new Error(`A request with ID "${payload.requestId}" is already in progress.`);
    }

    const conn = this.getConnection();
    const emit = (event: ChatStreamEvent): void => {
      if (!targetContents.isDestroyed()) {
        targetContents.send(IPC_CHANNELS.CHAT_STREAM_EVENT, event);
      }
    };

    if (!conn) {
      queueMicrotask(() => {
        emit({
          type: 'error',
          requestId: payload.requestId,
          code: 'sidecar_unavailable',
          message:
            'Local Python AI sidecar is not running. Start or retry the sidecar and try again.',
          retryable: true,
        });
      });
      return { accepted: false, requestId: payload.requestId };
    }

    const controller = new AbortController();
    const bodyJson = JSON.stringify({
      request_id: payload.requestId,
      message: payload.message,
      history: payload.history,
      ...(payload.model ? { model: payload.model } : {}),
    });

    let terminalEventEmitted = false;
    const emitTerminal = (event: ChatStreamEvent): void => {
      if (terminalEventEmitted) {
        return;
      }
      terminalEventEmitted = true;
      this.activeStreams.delete(payload.requestId);
      emit(event);
    };

    const req = http.request(
      {
        hostname: '127.0.0.1',
        port: conn.port,
        path: '/api/v1/chat/stream',
        method: 'POST',
        agent: false,
        headers: {
          'Content-Type': 'application/json',
          'Content-Length': Buffer.byteLength(bodyJson, 'utf-8'),
          Accept: 'text/event-stream',
          Authorization: `Bearer ${conn.token}`,
          'X-Saarthi-Session-Id': this.mainSessionId,
          Connection: 'close',
        },
      },
      (res) => {
        if (res.statusCode !== 200) {
          const errChunks: Buffer[] = [];
          res.on('data', (chunk: Buffer) => errChunks.push(chunk));
          res.on('end', () => {
            this.activeStreams.delete(payload.requestId);
            const errJson = safeParseJson(Buffer.concat(errChunks).toString('utf-8'));
            const detail =
              errJson && typeof errJson['detail'] === 'string' ? errJson['detail'] : null;
            const code =
              res.statusCode === 401 || res.statusCode === 403
                ? 'backend_auth_failed'
                : res.statusCode === 422
                  ? 'invalid_request'
                  : 'provider_unavailable';
            const message =
              detail ??
              (code === 'backend_auth_failed'
                ? 'Backend session authentication failed.'
                : `AI service returned HTTP ${String(res.statusCode ?? 'error')}.`);
            emitTerminal({
              type: 'error',
              requestId: payload.requestId,
              code,
              message,
              retryable: code === 'provider_unavailable',
            });
          });
          return;
        }

        let sseBuffer = '';
        const decoder = new StringDecoder('utf8');
        let citationsAlreadyDelivered = false;

        const failMalformed = (message: string): void => {
          emitTerminal({
            type: 'error',
            requestId: payload.requestId,
            code: 'malformed_stream',
            message,
            retryable: false,
          });
          res.destroy();
          req.destroy();
        };

        const admitAndEmitNonTerminal = (
          event: Extract<ChatStreamEvent, { type: 'delta' | 'citations' }>,
          rawRequestId: unknown
        ): boolean => {
          if (
            terminalEventEmitted ||
            entry.cancelledByUser ||
            !this.activeStreams.has(payload.requestId)
          ) {
            return false;
          }
          if (typeof rawRequestId !== 'string' || rawRequestId !== payload.requestId) {
            failMalformed('Stream event carried a mismatched or missing request identifier.');
            return false;
          }
          emit(event);
          return true;
        };

        const processFrame = (rawFrame: string): boolean => {
          if (terminalEventEmitted || entry.cancelledByUser) {
            return false;
          }

          let eventName = 'message';
          const dataLines: string[] = [];

          for (const line of rawFrame.split(/\r?\n/)) {
            if (!line || line.startsWith(':')) {
              continue;
            }
            if (line.startsWith('event:')) {
              eventName = line.slice(6).trim();
            } else if (line.startsWith('data:')) {
              dataLines.push(line.slice(5).trimStart());
            }
          }

          if (dataLines.length === 0) {
            return true;
          }

          const parsed = safeParseJson(dataLines.join('\n'));
          if (!parsed) {
            failMalformed('Received malformed JSON in SSE event frame.');
            return false;
          }

          if (eventName === 'delta') {
            if (citationsAlreadyDelivered) {
              failMalformed('Received delta event after memory citations frame.');
              return false;
            }
            if (typeof parsed['delta'] !== 'string') {
              failMalformed('Malformed stream delta payload.');
              return false;
            }
            return admitAndEmitNonTerminal(
              {
                type: 'delta',
                requestId: payload.requestId,
                delta: parsed['delta'],
              },
              parsed['request_id']
            );
          } else if (eventName === 'citations') {
            if (citationsAlreadyDelivered) {
              failMalformed('Received duplicate memory citations event.');
              return false;
            }
            const parsedCitations = parseCitationsPayload(parsed, payload.requestId);
            if (!parsedCitations) {
              failMalformed('Received invalid memory citations payload.');
              return false;
            }
            citationsAlreadyDelivered = true;
            return admitAndEmitNonTerminal(
              {
                type: 'citations',
                requestId: payload.requestId,
                schemaVersion: 1,
                attributionMode: 'context_provided',
                citations: parsedCitations,
              },
              parsed['request_id']
            );
          } else if (eventName === 'complete') {
            if (
              typeof parsed['request_id'] !== 'string' ||
              parsed['request_id'] !== payload.requestId
            ) {
              failMalformed(
                'Stream completion event carried a missing or mismatched request identifier.'
              );
              return false;
            }
            emitTerminal({
              type: 'complete',
              requestId: payload.requestId,
              provider: typeof parsed['provider'] === 'string' ? parsed['provider'] : 'gemini',
              model: typeof parsed['model'] === 'string' ? parsed['model'] : 'unknown',
              finishReason:
                typeof parsed['finish_reason'] === 'string' ? parsed['finish_reason'] : null,
              usage: parseUsage(parsed['usage']),
            });
            res.destroy();
            return false;
          } else if (eventName === 'error') {
            if (
              typeof parsed['request_id'] !== 'string' ||
              parsed['request_id'] !== payload.requestId
            ) {
              failMalformed(
                'Stream error event carried a missing or mismatched request identifier.'
              );
              return false;
            }
            emitTerminal({
              type: 'error',
              requestId: payload.requestId,
              code: typeof parsed['code'] === 'string' ? parsed['code'] : 'unexpected_error',
              message:
                typeof parsed['message'] === 'string'
                  ? parsed['message']
                  : 'An error occurred while generating a response.',
              retryable: Boolean(parsed['retryable']),
            });
            res.destroy();
            return false;
          }
          return true;
        };

        res.on('data', (chunk: Buffer) => {
          if (terminalEventEmitted || entry.cancelledByUser) {
            return;
          }
          sseBuffer += decoder.write(chunk);
          if (Buffer.byteLength(sseBuffer, 'utf8') > MAX_SSE_BUFFER_BYTES) {
            failMalformed('SSE stream exceeded maximum allowed frame buffer size.');
            return;
          }
          const frames = sseBuffer.split(/\r?\n\r?\n/);
          sseBuffer = frames.pop() ?? '';
          for (const frame of frames) {
            if (!processFrame(frame)) {
              break;
            }
          }
        });

        res.on('end', () => {
          const currentEntry = this.activeStreams.get(payload.requestId);
          this.activeStreams.delete(payload.requestId);
          const trailing = sseBuffer + decoder.end();
          if (
            !terminalEventEmitted &&
            !currentEntry?.cancelledByUser &&
            trailing.trim().length > 0
          ) {
            if (Buffer.byteLength(trailing, 'utf8') > MAX_SSE_BUFFER_BYTES) {
              failMalformed('SSE trailing frame exceeded maximum allowed buffer size.');
              return;
            }
            processFrame(trailing);
          }
          if (!terminalEventEmitted) {
            if (currentEntry?.cancelledByUser) {
              emitTerminal({
                type: 'error',
                requestId: payload.requestId,
                code: 'request_cancelled',
                message: 'Generation was cancelled.',
                retryable: false,
              });
            } else {
              emitTerminal({
                type: 'error',
                requestId: payload.requestId,
                code: 'network_interrupted',
                message: 'The response stream ended unexpectedly before completion.',
                retryable: true,
              });
            }
          }
        });
      }
    );

    const entry: ActiveStreamEntry = {
      controller,
      request: req,
      cancelledByUser: false,
      cancelTerminal: () => {
        emitTerminal({
          type: 'error',
          requestId: payload.requestId,
          code: 'request_cancelled',
          message: 'Generation was cancelled.',
          retryable: false,
        });
      },
    };
    this.activeStreams.set(payload.requestId, entry);

    req.on('error', () => {
      this.activeStreams.delete(payload.requestId);
      if (entry.cancelledByUser) {
        entry.cancelTerminal();
      } else {
        emitTerminal({
          type: 'error',
          requestId: payload.requestId,
          code: 'network_interrupted',
          message: 'Connection to the local AI backend was interrupted.',
          retryable: true,
        });
      }
    });

    req.write(bodyJson);
    req.end();

    return { accepted: true, requestId: payload.requestId };
  }

  public async cancelStream(requestId: string): Promise<ChatCancelAck> {
    const entry = this.activeStreams.get(requestId);
    const hadLocalStream = entry !== undefined;
    if (entry) {
      entry.cancelledByUser = true;
      entry.cancelTerminal();
      entry.controller.abort();
      this.activeStreams.delete(requestId);
      entry.request.destroy();
    }

    const conn = this.getConnection();
    if (!conn) {
      return { cancelled: hadLocalStream, requestId };
    }

    const backendCancelled = await new Promise<boolean>((resolve) => {
      const req = http.request(
        {
          hostname: '127.0.0.1',
          port: conn.port,
          path: `/api/v1/chat/${encodeURIComponent(requestId)}/cancel`,
          method: 'POST',
          agent: false,
          timeout: 1500,
          headers: {
            Authorization: `Bearer ${conn.token}`,
            'X-Saarthi-Session-Id': this.mainSessionId,
            Accept: 'application/json',
            Connection: 'close',
          },
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (c: Buffer) => chunks.push(c));
          res.on('end', () => {
            if (res.statusCode !== 200) {
              resolve(hadLocalStream);
              return;
            }
            const parsed = safeParseJson(Buffer.concat(chunks).toString('utf-8'));
            resolve(hadLocalStream || Boolean(parsed?.['cancelled']));
          });
        }
      );

      req.on('timeout', () => {
        req.destroy();
        resolve(hadLocalStream);
      });
      req.on('error', () => {
        resolve(hadLocalStream);
      });
      req.end();
    });

    return { cancelled: backendCancelled, requestId };
  }

  public cancelAll(): void {
    for (const [requestId, entry] of this.activeStreams.entries()) {
      entry.cancelledByUser = true;
      entry.cancelTerminal();
      entry.controller.abort();
      this.activeStreams.delete(requestId);
      entry.request.destroy();
    }
  }
}
