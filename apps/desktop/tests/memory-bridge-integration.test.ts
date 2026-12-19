// @vitest-environment node
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { MainChatBridge } from '@main/chatBridge';
import { MainMemoryBridge, type MemoryConfirmationRequest } from '@main/memoryBridge';
import { createMainSessionIdentity } from '@main/sessionIdentity';
import {
  validateChatStreamPayload,
  validateMemoryCreatePayload,
  validateMemoryProposalApprovePayload,
  validateMemoryUpdatePayload,
} from '@main/security';
import { scrubSensitiveOutput, SidecarSupervisor } from '@main/sidecar';
import { IPC_CHANNELS, type ChatStreamEvent } from '@shared/contracts';

const BACKEND_DIR = path.resolve(__dirname, '../../backend');
const PYTHON_EXE = path.join(BACKEND_DIR, '.venv', 'Scripts', 'python.exe');
const shouldSkipWithoutVenv = !fs.existsSync(PYTHON_EXE) && !process.env['CI'];

function rawHttpJson(params: {
  port: number;
  method: string;
  path: string;
  headers: Record<string, string>;
  body?: unknown;
}): Promise<{ status: number; json: Record<string, unknown> }> {
  const payload = params.body !== undefined ? JSON.stringify(params.body) : undefined;
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port: params.port,
        path: params.path,
        method: params.method,
        agent: false,
        headers: {
          Accept: 'application/json',
          Connection: 'close',
          ...(payload !== undefined
            ? {
                'Content-Type': 'application/json',
                'Content-Length': Buffer.byteLength(payload, 'utf8'),
              }
            : {}),
          ...params.headers,
        },
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (c: Buffer) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          resolve({
            status: res.statusCode ?? 0,
            json: text ? (JSON.parse(text) as Record<string, unknown>) : {},
          });
        });
      }
    );
    req.on('error', reject);
    if (payload !== undefined) {
      req.write(payload);
    }
    req.end();
  });
}

describe('Phase 6 Stage 4 Main Memory IPC Security Validators', () => {
  it('rejects Renderer-forged approval keys and explicit_user_confirmed booleans in IPC payloads', () => {
    expect(() =>
      validateMemoryCreatePayload({
        category: 'fact',
        content: 'Attempt forged approval',
        explicitUserConfirmed: true,
      })
    ).toThrow(/Disallowed memory create key/);

    expect(() =>
      validateMemoryCreatePayload({
        category: 'fact',
        content: 'Attempt forged token',
        approvalToken: 'fake-token',
      })
    ).toThrow(/Disallowed memory create key/);

    expect(() =>
      validateMemoryUpdatePayload({
        memoryId: 'mem_abc123',
        sourceConversationId: 'conv_tamper',
      })
    ).toThrow(/Disallowed memory update key/);

    expect(() =>
      validateMemoryCreatePayload({
        category: 'fact',
        content: 'Attempt forged approvalSource',
        approvalSource: 'auto_preference',
      })
    ).toThrow(/Disallowed memory create key/);

    expect(() =>
      validateMemoryProposalApprovePayload({
        proposalId: 'prop_abc123',
        sensitiveConsentAcknowledged: true,
      })
    ).toThrow(/Disallowed proposal approve key/);

    for (const spoofKey of [
      'sessionId',
      'session_id',
      'ownerSessionId',
      'owner_session_id',
      'X-Saarthi-Session-Id',
    ]) {
      expect(() =>
        validateChatStreamPayload({
          requestId: 'req_forged_1',
          message: 'Hello Saarthi',
          history: [],
          [spoofKey]: 'sess_victim_99',
        })
      ).toThrow(/Invalid chat payload key/);
      expect(() =>
        validateMemoryCreatePayload({
          category: 'fact',
          content: 'Attempt spoof',
          [spoofKey]: 'sess_victim_99',
        })
      ).toThrow(/Disallowed memory create key/);
      expect(() =>
        validateMemoryProposalApprovePayload({
          proposalId: 'prop_abc123',
          [spoofKey]: 'sess_victim_99',
        })
      ).toThrow(/Disallowed proposal approve key/);
    }
  });

  it('scrubs SAARTHI_APPROVAL_SECRET alongside SAARTHI_AUTH_TOKEN in logs', () => {
    const scrubbed = scrubSensitiveOutput(
      'SAARTHI_APPROVAL_SECRET=secret_xyz SAARTHI_AUTH_TOKEN=tok_abc'
    );
    expect(scrubbed).not.toContain('secret_xyz');
    expect(scrubbed).not.toContain('tok_abc');
  });
});

describe.skipIf(shouldSkipWithoutVenv)(
  'Phase 6 Stage 4 Real Integration: Electron MainMemoryBridge -> Authenticated Python FastAPI Sidecar',
  () => {
    let dataDir: string | undefined;
    let supervisor: SidecarSupervisor | undefined;
    let allowConfirm = true;
    const confirmCalls: MemoryConfirmationRequest[] = [];
    let bridge: MainMemoryBridge;
    let chatBridge: MainChatBridge;
    const mainSessionIdentity = createMainSessionIdentity();
    const prevAiProvider = process.env['SAARTHI_AI_PROVIDER'];
    const hadAiProviderEnv = Object.prototype.hasOwnProperty.call(
      process.env,
      'SAARTHI_AI_PROVIDER'
    );

    beforeAll(async () => {
      process.env['SAARTHI_AI_PROVIDER'] = 'mock';
      dataDir = await fsp.mkdtemp(path.join(os.tmpdir(), 'saarthi-mem-int-'));
      const activeSupervisor = new SidecarSupervisor({
        backendDir: BACKEND_DIR,
        pythonExecutable: PYTHON_EXE,
        dataDir,
        startupTimeoutMs: 12_000,
        gracefulShutdownTimeoutMs: 3_500,
      });
      supervisor = activeSupervisor;
      const status = await activeSupervisor.start();
      expect(status.state).toBe('ready');

      const conn = activeSupervisor.getConnectionConfig();
      expect(conn).not.toBeNull();
      if (conn) {
        const aiStatus = await rawHttpJson({
          port: conn.port,
          method: 'GET',
          path: '/api/v1/ai/status',
          headers: { Authorization: `Bearer ${conn.token}` },
        });
        expect(aiStatus.status).toBe(200);
        expect(aiStatus.json['provider']).toBe('mock');
      }

      chatBridge = new MainChatBridge(
        () => activeSupervisor.getConnectionConfig(),
        mainSessionIdentity
      );
      bridge = new MainMemoryBridge({
        getConnection: () => activeSupervisor.getConnectionConfig(),
        sessionIdentity: mainSessionIdentity,
        confirmMemoryAction: vi.fn((req: MemoryConfirmationRequest) => {
          confirmCalls.push(req);
          return Promise.resolve(allowConfirm);
        }),
      });
    }, 20_000);

    afterAll(async () => {
      try {
        if (supervisor) {
          await supervisor.stop();
        }
        if (dataDir) {
          await fsp.rm(dataDir, { recursive: true, force: true });
        }
      } finally {
        if (hadAiProviderEnv && prevAiProvider !== undefined) {
          process.env['SAARTHI_AI_PROVIDER'] = prevAiProvider;
        } else {
          delete process.env['SAARTHI_AI_PROVIDER'];
        }
      }
    });

    it('issues 256-bit single-use Main approvals, executes real SQLite CRUD, and denies cancelled confirmations', async () => {
      const conn = supervisor?.getConnectionConfig() ?? null;
      expect(conn).not.toBeNull();
      if (!conn || !conn.approvalSecret) {
        throw new Error('Expected active sidecar connection with approvalSecret.');
      }
      expect(conn.token).toMatch(/^[a-f0-9]{64}$/);
      expect(conn.approvalSecret).toMatch(/^[a-f0-9]{64}$/);
      expect(conn.approvalSecret).not.toBe(conn.token);

      // 1. User cancels confirmation in Main -> fails closed before calling backend
      allowConfirm = false;
      await expect(
        bridge.createMemory({
          category: 'fact',
          content: 'Should never be saved when Main cancels.',
        })
      ).rejects.toThrow(/confirmation denied in Electron Main/i);
      expect((await bridge.listMemories()).total).toBe(0);

      // 2. Approved CREATE + timezone-aware future expiry -> real SQLite persistence + normalized UTC
      allowConfirm = true;
      const created = await bridge.createMemory({
        category: 'Project Context',
        content: 'Saarthi Electron Main one-time approval test.',
        entities: ['Saarthi', 'Electron'],
        expiresAt: '2028-12-19T17:30:00+05:30',
      });
      expect(created.category).toBe('project_context');
      expect(created.provenance.approvalSource).toBe('manual');
      expect(created.expiresAt).toBe('2028-12-19T12:00:00.000000Z');
      expect(JSON.stringify(created)).not.toContain(conn.approvalSecret);

      // 3. Direct loopback call WITHOUT Main approval token fails closed even with bearer token
      const unapprovedDirect = await rawHttpJson({
        port: conn.port,
        method: 'POST',
        path: '/api/v1/memories',
        headers: {
          Authorization: `Bearer ${conn.token}`,
          'X-Saarthi-Session-Id': bridge.getMainSessionId(),
          'X-Saarthi-Memory-Action': 'user_confirmed',
        },
        body: {
          category: 'fact',
          content: 'Direct bypass attempt.',
          authorization: {
            approval_source: 'user_confirmed',
            explicit_user_confirmed: true,
          },
        },
      });
      expect(unapprovedDirect.status).toBe(403);

      // 4. GET + LIST + FTS5 SEARCH via MainMemoryBridge
      const fetched = await bridge.getMemory(created.id);
      expect(fetched.id).toBe(created.id);
      const searchRes = await bridge.searchMemories({ query: 'one-time approval' });
      expect(searchRes.totalReturned).toBe(1);

      // 5. UPDATE via MainMemoryBridge (minted for exact memoryId + patch body)
      const updated = await bridge.updateMemory({
        memoryId: created.id,
        content: 'Updated via single-use Main approval.',
        isPinned: true,
      });
      expect(updated.content).toBe('Updated via single-use Main approval.');
      expect(updated.isPinned).toBe(true);

      // 6. Replay of one-time Main-minted token directly against FastAPI fails closed (403)
      const mintedOnce = bridge.issueApprovalToken({
        approvalSecret: conn.approvalSecret,
        operation: 'delete',
        memoryId: created.id,
        payloadHash: '0000000000000000000000000000000000000000000000000000000000000000',
      });
      const mismatchDel = await rawHttpJson({
        port: conn.port,
        method: 'DELETE',
        path: `/api/v1/memories/${created.id}`,
        headers: {
          Authorization: `Bearer ${conn.token}`,
          'X-Saarthi-Session-Id': bridge.getMainSessionId(),
          'X-Saarthi-Approval-Token': mintedOnce,
        },
      });
      expect(mismatchDel.status).toBe(403);

      // 7. Spoofed incog_ prefix via MainMemoryBridge still fails closed on backend
      await expect(
        bridge.createMemory({
          category: 'fact',
          content: 'Attempt incognito spoof through Main bridge.',
          sourceConversationId: 'incog_spoofed_123',
        })
      ).rejects.toThrow(/incognito/i);

      // 8. Approved DELETE via MainMemoryBridge removes record + FTS5 hit
      const delRes = await bridge.deleteMemory({ memoryId: created.id });
      expect(delRes).toEqual({ id: created.id, deleted: true });
      expect((await bridge.searchMemories({ query: 'single-use' })).totalReturned).toBe(0);

      // 9. Stage 5 Main->FastAPI extraction -> volatile RAM proposal -> Main one-time approval
      const extractRes = await rawHttpJson({
        port: conn.port,
        method: 'POST',
        path: '/api/v1/memories/extract',
        headers: {
          Authorization: `Bearer ${conn.token}`,
          'X-Saarthi-Session-Id': bridge.getMainSessionId(),
        },
        body: {
          turn_id: 'turn_main_prop_01',
          user_message: 'Always reply in concise Hinglish bullet points for Saarthi tasks.',
          assistant_reply: 'Noted!',
          turn_completed: true,
        },
      });
      expect(extractRes.status).toBe(200);
      expect((await bridge.listMemories()).total).toBe(0);
      const pending = await bridge.listProposals();
      expect(pending.total).toBe(1);
      const prop = pending.items[0];
      expect(prop?.category).toBe('preference');

      if (!prop) {
        throw new Error('Expected volatile proposal from extraction.');
      }
      const approvedSaved = await bridge.approveProposal({
        proposalId: prop.proposalId,
        isPinned: true,
      });
      expect(approvedSaved.isPinned).toBe(true);
      expect(approvedSaved.provenance.approvalSource).toBe('user_confirmed');
      expect((await bridge.listProposals()).total).toBe(0);
      expect((await bridge.listMemories()).total).toBe(1);

      expect(confirmCalls.map((c) => c.operation)).toEqual([
        'create',
        'create',
        'update',
        'create',
        'delete',
        'create',
      ]);

      // Clean up Stage 4/5 test row before the Chat->Memory E2E test below
      const delPropMem = await bridge.deleteMemory({ memoryId: approvedSaved.id });
      expect(delPropMem.deleted).toBe(true);
    }, 20_000);

    it('shares one MainSessionIdentity across MainChatBridge and MainMemoryBridge for live Chat->Extraction->Proposal isolation', async () => {
      const conn = supervisor?.getConnectionConfig() ?? null;
      expect(conn).not.toBeNull();
      if (!conn) {
        throw new Error('Expected active sidecar connection.');
      }

      expect(chatBridge.getMainSessionId()).toBe(mainSessionIdentity.sessionId);
      expect(bridge.getMainSessionId()).toBe(mainSessionIdentity.sessionId);

      // 1. Verify exact X-Saarthi-Session-Id header sent by both MainChatBridge & MainMemoryBridge
      const capturedHeaders: Array<{
        path: string;
        method: string;
        sessionId: string | undefined;
      }> = [];
      const headerServer = http.createServer((req, res) => {
        const hdr = req.headers['x-saarthi-session-id'];
        capturedHeaders.push({
          path: req.url ?? '',
          method: req.method ?? '',
          sessionId: typeof hdr === 'string' ? hdr : undefined,
        });
        if (req.url === '/api/v1/chat/stream') {
          res.writeHead(200, { 'Content-Type': 'text/event-stream' });
          res.end(
            'event: complete\ndata: {"request_id":"req_hdr_chk","provider":"mock","model":"mock-saarthi-v1","finish_reason":"stop","usage":null}\n\n'
          );
          return;
        }
        if (req.url === '/api/v1/ai/status') {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(
            '{"provider":"mock","configured":true,"ready":true,"default_model":"mock-saarthi-v1","status":"mock_mode","message":"ok"}'
          );
          return;
        }
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end('{"items":[],"total":0,"cancelled":true}');
      });
      await new Promise<void>((resolve) => {
        headerServer.listen(0, '127.0.0.1', resolve);
      });
      try {
        const addr = headerServer.address();
        const spyPort = typeof addr === 'object' && addr !== null ? addr.port : 0;
        const sharedSpyIdentity = createMainSessionIdentity();
        const spyConn = {
          port: spyPort,
          token: conn.token,
          ...(conn.approvalSecret !== undefined ? { approvalSecret: conn.approvalSecret } : {}),
        };
        const spyChat = new MainChatBridge(() => spyConn, sharedSpyIdentity);
        const spyMem = new MainMemoryBridge({
          getConnection: () => spyConn,
          sessionIdentity: sharedSpyIdentity,
          confirmMemoryAction: () => Promise.resolve(true),
        });
        await spyChat.getAiStatus();
        await new Promise<void>((resolve) => {
          spyChat.startStream(
            { requestId: 'req_hdr_chk', message: 'Check header', history: [] },
            {
              isDestroyed: () => false,
              send: (_ch, evt) => {
                const chatEvt = evt as ChatStreamEvent;
                if (chatEvt.type === 'complete' || chatEvt.type === 'error') {
                  resolve();
                }
              },
            }
          );
        });
        await spyChat.cancelStream('req_hdr_chk');
        await spyMem.listProposals();

        expect(capturedHeaders.map((h) => h.path)).toEqual([
          '/api/v1/ai/status',
          '/api/v1/chat/stream',
          '/api/v1/chat/req_hdr_chk/cancel',
          '/api/v1/memories/proposals',
        ]);
        for (const h of capturedHeaders) {
          expect(h.sessionId).toBe(sharedSpyIdentity.sessionId);
        }
      } finally {
        headerServer.closeAllConnections();
        await new Promise<void>((resolve) => {
          headerServer.close(() => {
            resolve();
          });
        });
      }

      // 2. End-to-end live desktop chat stream -> automatic extraction -> owner-bound RAM proposal
      await new Promise<void>((resolve, reject) => {
        const ack = chatBridge.startStream(
          {
            requestId: 'req_chat_e2e_mem_01',
            message: 'I prefer compact monochrome terminal dashboards for coding tasks.',
            history: [],
          },
          {
            isDestroyed: () => false,
            send: (channel, data) => {
              if (channel !== IPC_CHANNELS.CHAT_STREAM_EVENT) {
                return;
              }
              const evt = data as ChatStreamEvent;
              if (evt.type === 'complete') {
                resolve();
              } else if (evt.type === 'error') {
                reject(new Error(`Unexpected chat error: ${evt.code} ${evt.message}`));
              }
            },
          }
        );
        expect(ack.accepted).toBe(true);
      });

      let chatProposalId: string | undefined;
      for (let attempt = 0; attempt < 25; attempt++) {
        const listed = await bridge.listProposals();
        const found = listed.items.find((p) => p.sourceTurnId === 'req_chat_e2e_mem_01');
        if (found) {
          chatProposalId = found.proposalId;
          break;
        }
        await new Promise((r) => setTimeout(r, 40));
      }
      expect(chatProposalId).toBeDefined();
      if (!chatProposalId) {
        throw new Error('Expected chat turn to schedule and create an owner-bound proposal.');
      }

      // 3. Separate second session cannot enumerate, read, or dismiss Main's chat proposal
      const foreignHeaders = {
        Authorization: `Bearer ${conn.token}`,
        'X-Saarthi-Session-Id': 'sess_foreign_attacker_99',
      };
      const foreignList = await rawHttpJson({
        port: conn.port,
        method: 'GET',
        path: '/api/v1/memories/proposals',
        headers: foreignHeaders,
      });
      expect(foreignList.status).toBe(200);
      expect(foreignList.json['total']).toBe(0);

      const foreignGet = await rawHttpJson({
        port: conn.port,
        method: 'GET',
        path: `/api/v1/memories/proposals/${chatProposalId}`,
        headers: foreignHeaders,
      });
      expect(foreignGet.status).toBe(404);

      const foreignDismiss = await rawHttpJson({
        port: conn.port,
        method: 'DELETE',
        path: `/api/v1/memories/proposals/${chatProposalId}`,
        headers: foreignHeaders,
      });
      expect(foreignDismiss.status).toBe(404);

      // 4. Owning Main session approves and persists into real SQLite cleanly
      const savedFromChat = await bridge.approveProposal({ proposalId: chatProposalId });
      expect(savedFromChat.content).toContain('compact monochrome terminal dashboards');
      expect((await bridge.listProposals()).total).toBe(0);
      expect((await bridge.listMemories()).total).toBe(1);
    }, 20_000);
  }
);
