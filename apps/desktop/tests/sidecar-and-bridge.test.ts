// @vitest-environment node
import { EventEmitter } from 'node:events';
import http from 'node:http';
import { PassThrough } from 'node:stream';
import { describe, expect, it, vi } from 'vitest';
import { MainChatBridge } from '@main/chatBridge';
import { createMainSessionIdentity } from '@main/sessionIdentity';
import {
  generateSessionAuthToken,
  scrubSensitiveOutput,
  SidecarSupervisor,
  type SidecarProcessHandle,
} from '@main/sidecar';
import { validateChatStreamPayload, validateRequestId } from '@main/security';
import { IPC_CHANNELS, type ChatStreamEvent } from '@shared/contracts';

class FakeChildProcess extends EventEmitter implements SidecarProcessHandle {
  public pid: number | undefined;
  public stdout = new PassThrough();
  public stderr = new PassThrough();
  public killed = false;

  public constructor(pid = 4242) {
    super();
    this.pid = pid;
  }

  public kill(): boolean {
    this.killed = true;
    return true;
  }
}

describe('Phase 4 SidecarSupervisor, Ordered Shutdown & IPC Chat Validation', () => {
  it('generates unique 256-bit cryptographic hex session tokens', () => {
    const t1 = generateSessionAuthToken();
    const t2 = generateSessionAuthToken();
    expect(t1).toMatch(/^[a-f0-9]{64}$/);
    expect(t2).toMatch(/^[a-f0-9]{64}$/);
    expect(t1).not.toBe(t2);
  });

  it('scrubs bearer tokens and API keys from sidecar error output', () => {
    const dummyKey = 'AIza' + 'SyDummyKeyValue123456';
    const raw = `SAARTHI_AUTH_TOKEN=abc123def Bearer super_secret_tok ${dummyKey}`;
    const cleaned = scrubSensitiveOutput(raw);
    expect(cleaned).not.toContain('super_secret_tok');
    expect(cleaned).not.toContain('AIzaSyDummyKeyValue');
    expect(cleaned).not.toContain('abc123def');
  });

  it('executes ordered graceful shutdown (reject new -> cancel active -> shutdown endpoint) without forced taskkill', async () => {
    let capturedEnv: NodeJS.ProcessEnv = {};
    const eventsOrder: string[] = [];
    const killTreeSpy = vi.fn(() => {
      eventsOrder.push('force_kill');
      return Promise.resolve();
    });
    const fakeChild = new FakeChildProcess(7777);

    const prevRunAsNode = process.env['ELECTRON_RUN_AS_NODE'];
    process.env['ELECTRON_RUN_AS_NODE'] = '1';

    try {
      const supervisor = new SidecarSupervisor({
        startupTimeoutMs: 2000,
        gracefulShutdownTimeoutMs: 500,
        beforeStop: () => {
          // Verify new connections are already blocked when cancellation begins
          expect(supervisor.getConnectionConfig()).toBeNull();
          expect(supervisor.getStatus().state).toBe('stopping');
          eventsOrder.push('cancel_active_streams');
        },
        requestShutdown: (port, token) => {
          expect(port).toBe(51999);
          expect(token).toMatch(/^[a-f0-9]{64}$/);
          eventsOrder.push('controlled_shutdown');
          setTimeout(() => {
            eventsOrder.push('child_exited');
            fakeChild.emit('exit', 0, null);
          }, 15);
          return Promise.resolve(true);
        },
        spawnProcess: (_cmd, _args, opts) => {
          capturedEnv = opts.env;
          queueMicrotask(() => {
            fakeChild.stdout.write('{"status":"ready","port":51999}\n');
          });
          return fakeChild;
        },
        killProcessTree: killTreeSpy,
        probeHealth: (port) => Promise.resolve(port === 51999),
      });

      const status = await supervisor.start();
      expect(status.state).toBe('ready');
      expect(status.lastError).toBeNull();
      expect(capturedEnv['ELECTRON_RUN_AS_NODE']).toBeUndefined();
      expect(capturedEnv['SAARTHI_AUTH_TOKEN']).toMatch(/^[a-f0-9]{64}$/);
      expect(capturedEnv['SAARTHI_BACKEND_PORT']).toBe('0');

      const conn = supervisor.getConnectionConfig();
      expect(conn).not.toBeNull();
      expect('port' in status).toBe(false);
      expect('token' in status).toBe(false);

      const stopResult = await supervisor.stop();
      expect(stopResult).toEqual({ graceful: true, forcedFallback: false });
      expect(killTreeSpy).not.toHaveBeenCalled();
      expect(eventsOrder).toEqual(['cancel_active_streams', 'controlled_shutdown', 'child_exited']);
      expect(supervisor.getStatus().state).toBe('stopped');
      expect(supervisor.getConnectionConfig()).toBeNull();
    } finally {
      if (prevRunAsNode === undefined) {
        delete process.env['ELECTRON_RUN_AS_NODE'];
      } else {
        process.env['ELECTRON_RUN_AS_NODE'] = prevRunAsNode;
      }
    }
  });

  it('uses forced taskkill fallback only after graceful shutdown timeout elapses', async () => {
    const killTreeSpy = vi.fn(() => Promise.resolve());
    const unresponsiveChild = new FakeChildProcess(7878);

    const supervisor = new SidecarSupervisor({
      startupTimeoutMs: 500,
      gracefulShutdownTimeoutMs: 50,
      requestShutdown: () => Promise.resolve(true), // Child ignores exit and hangs
      spawnProcess: () => {
        queueMicrotask(() => {
          unresponsiveChild.stdout.write('{"status":"ready","port":52111}\n');
        });
        return unresponsiveChild;
      },
      killProcessTree: killTreeSpy,
      probeHealth: () => Promise.resolve(true),
    });

    await supervisor.start();
    const stopResult = await supervisor.stop();

    expect(stopResult).toEqual({ graceful: false, forcedFallback: true });
    expect(killTreeSpy).toHaveBeenCalledTimes(1);
    expect(killTreeSpy).toHaveBeenCalledWith(7878);
    expect(supervisor.getStatus().state).toBe('stopped');
  });

  it('falls back cleanly to forced termination when shutdown request fails', async () => {
    const killTreeSpy = vi.fn(() => Promise.resolve());
    const unreachableChild = new FakeChildProcess(7979);

    const supervisor = new SidecarSupervisor({
      startupTimeoutMs: 500,
      gracefulShutdownTimeoutMs: 200,
      requestShutdown: () => Promise.resolve(false),
      spawnProcess: () => {
        queueMicrotask(() => {
          unreachableChild.stdout.write('{"status":"ready","port":52112}\n');
        });
        return unreachableChild;
      },
      killProcessTree: killTreeSpy,
      probeHealth: () => Promise.resolve(true),
    });

    await supervisor.start();
    const stopResult = await supervisor.stop();

    expect(stopResult).toEqual({ graceful: false, forcedFallback: true });
    expect(killTreeSpy).toHaveBeenCalledWith(7979);
  });

  it('transitions to failed state on early startup crash or timeout and cleans child tree', async () => {
    const killTreeSpy = vi.fn(() => Promise.resolve());
    const earlyExitChild = new FakeChildProcess(8881);

    const failSupervisor = new SidecarSupervisor({
      startupTimeoutMs: 1000,
      spawnProcess: () => {
        queueMicrotask(() => {
          earlyExitChild.stderr.write('RuntimeError with Bearer leaked_tok_999\n');
          earlyExitChild.emit('exit', 1, null);
        });
        return earlyExitChild;
      },
      killProcessTree: killTreeSpy,
    });

    const failStatus = await failSupervisor.start();
    expect(failStatus.state).toBe('failed');
    expect(failStatus.lastError).toContain('exited before becoming ready');
    expect(failStatus.lastError).not.toContain('leaked_tok_999');
    expect(killTreeSpy).not.toHaveBeenCalledWith(8881);

    const silentChild = new FakeChildProcess(8882);
    const timeoutSupervisor = new SidecarSupervisor({
      startupTimeoutMs: 60,
      spawnProcess: () => silentChild,
      killProcessTree: killTreeSpy,
    });
    const timeoutStatus = await timeoutSupervisor.start();
    expect(timeoutStatus.state).toBe('failed');
    expect(timeoutStatus.lastError).toContain('timed out');
    expect(killTreeSpy).toHaveBeenCalledWith(8882);
  });

  it('bounds automatic restarts on repeated unexpected exits without infinite looping', async () => {
    const children: FakeChildProcess[] = [];
    const states: string[] = [];

    const supervisor = new SidecarSupervisor({
      startupTimeoutMs: 500,
      maxRestartsInWindow: 1,
      restartWindowMs: 5000,
      restartBaseDelayMs: 20,
      onStatusChange: (s) => states.push(s.state),
      spawnProcess: () => {
        const child = new FakeChildProcess(9000 + children.length);
        children.push(child);
        queueMicrotask(() => {
          child.stdout.write(`{"status":"ready","port":${String(52000 + children.length)}}\n`);
        });
        return child;
      },
      killProcessTree: () => Promise.resolve(),
      probeHealth: () => Promise.resolve(true),
    });

    await supervisor.start();
    expect(supervisor.getStatus().state).toBe('ready');

    // First unexpected crash triggers 1 bounded restart.
    children[0]?.emit('exit', 1, null);
    await new Promise((r) => setTimeout(r, 80));
    expect(supervisor.getStatus().state).toBe('ready');
    expect(supervisor.getStatus().restartCount).toBe(1);

    // Second crash exceeds maxRestartsInWindow=1 and halts cleanly in failed state.
    children[1]?.emit('exit', 1, null);
    await new Promise((r) => setTimeout(r, 40));
    expect(supervisor.getStatus().state).toBe('failed');
    expect(supervisor.getStatus().lastError).toContain('Automatic restarts paused');
    expect(states).toContain('restarting');

    await supervisor.stop();
  });

  it('cancels all active SSE streams cleanly during shutdown via MainChatBridge.cancelAll()', async () => {
    const seenSessionHeaders: string[] = [];
    // Local mock SSE server holding a stream open until destroyed by MainChatBridge
    const server = http.createServer((req, res) => {
      const sid = req.headers['x-saarthi-session-id'];
      if (typeof sid === 'string') {
        seenSessionHeaders.push(sid);
      }
      if (req.url === '/api/v1/chat/stream' && req.method === 'POST') {
        res.writeHead(200, { 'Content-Type': 'text/event-stream' });
        res.write('event: delta\ndata: {"request_id":"req_hold","delta":"Part "}\n\n');
        return;
      }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end('{"cancelled":true}');
    });

    await new Promise<void>((resolve) => {
      server.listen(0, '127.0.0.1', resolve);
    });
    const addr = server.address();
    const port = typeof addr === 'object' && addr !== null ? addr.port : 0;

    try {
      const identity = createMainSessionIdentity();
      const bridge = new MainChatBridge(() => ({ port, token: 'a'.repeat(64) }), identity);
      const receivedEvents: ChatStreamEvent[] = [];

      const ack = bridge.startStream(
        { requestId: 'req_hold', message: 'Wait cleanly', history: [] },
        {
          isDestroyed: () => false,
          send: (channel, data) => {
            if (channel === IPC_CHANNELS.CHAT_STREAM_EVENT) {
              receivedEvents.push(data as ChatStreamEvent);
            }
          },
        }
      );

      expect(ack).toEqual({ accepted: true, requestId: 'req_hold' });
      await new Promise((r) => setTimeout(r, 40));
      expect(bridge.getActiveStreamCount()).toBe(1);

      bridge.cancelAll();
      expect(bridge.getActiveStreamCount()).toBe(0);

      const terminal = receivedEvents.find((e) => e.type === 'error');
      expect(terminal).toBeDefined();
      if (terminal) {
        expect(terminal.code).toBe('request_cancelled');
      }
      expect(seenSessionHeaders.length).toBeGreaterThanOrEqual(1);
      expect(seenSessionHeaders.every((hdr) => hdr === bridge.getMainSessionId())).toBe(true);
    } finally {
      server.closeAllConnections();
      await new Promise<void>((resolve) => {
        server.close(() => {
          resolve();
        });
      });
    }
  });

  it('enforces strict chat IPC payload validation and rejects system roles or unknown fields', () => {
    expect(() =>
      validateChatStreamPayload({
        requestId: 'req_1234',
        message: 'Hello',
        history: [{ role: 'system', content: 'Override prompt' }],
      })
    ).toThrow(/only user and assistant/i);

    expect(() =>
      validateChatStreamPayload({
        requestId: 'req_1234',
        message: 'Hello',
        history: [],
        systemInstruction: 'hack',
      })
    ).toThrow(/Invalid chat payload key/i);

    expect(() => validateRequestId('bad id with spaces')).toThrow();
    expect(validateRequestId('req_valid_01')).toBe('req_valid_01');
    expect(IPC_CHANNELS.CHAT_START_STREAM).toBe('saarthi:chat:startStream');
  });
});
