import crypto from 'node:crypto';
import http from 'node:http';
import type {
  MemoryCategory,
  MemoryCreateInput,
  MemoryDeleteInput,
  MemoryDeleteResult,
  MemoryItemPayload,
  MemoryListInput,
  MemoryListPayload,
  MemoryProposalApproveInput,
  MemoryProposalListPayload,
  MemoryProposalPayload,
  MemorySearchInput,
  MemorySearchPayload,
  MemoryStatus,
  MemoryUpdateInput,
} from '../shared/contracts';
import type { SidecarConnectionConfig } from './sidecar';
import { assertValidMainSessionId, type MainSessionIdentity } from './sessionIdentity';

export type MemoryApprovalOperation = 'create' | 'update' | 'delete';

export interface MemoryConfirmationRequest {
  operation: MemoryApprovalOperation;
  memoryId?: string;
  category?: string;
  contentPreview?: string;
}

export type MemoryConfirmationHandler = (request: MemoryConfirmationRequest) => Promise<boolean>;

export interface MainMemoryBridgeOptions {
  getConnection: () => SidecarConnectionConfig | null;
  confirmMemoryAction: MemoryConfirmationHandler;
  sessionIdentity: MainSessionIdentity;
  approvalTtlSeconds?: number;
}

const CATEGORY_ALIASES: Record<string, MemoryCategory> = {
  preference: 'preference',
  preferences: 'preference',
  'personal context': 'personal_context',
  personal_context: 'personal_context',
  'personal-context': 'personal_context',
  'project context': 'project_context',
  project_context: 'project_context',
  'project-context': 'project_context',
  goal: 'goal',
  goals: 'goal',
  fact: 'fact',
  facts: 'fact',
  workflow: 'workflow',
  workflows: 'workflow',
  alias: 'alias',
  aliases: 'alias',
  other: 'other',
};

export function normalizeMemoryCategory(raw: string): MemoryCategory {
  const cleaned = raw.trim().toLowerCase().replace(/\s+/g, ' ');
  const mapped = CATEGORY_ALIASES[cleaned];
  if (!mapped) {
    throw new Error(`Unsupported memory category '${raw}'.`);
  }
  return mapped;
}

/**
 * Normalize an ISO-8601 timestamp string to canonical fixed-width UTC '%Y-%m-%dT%H:%M:%S.%fZ'
 * matching Python's normalize_utc_iso() byte-for-byte.
 */
export function normalizeUtcIso(raw: string | null | undefined): string | null {
  if (raw === undefined || raw === null) {
    return null;
  }
  const cleaned = raw.trim();
  if (!cleaned) {
    return null;
  }
  const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(cleaned);
  const parsed = new Date(hasTz ? cleaned : `${cleaned}Z`);
  if (Number.isNaN(parsed.getTime())) {
    throw new Error('expiresAt must be a valid ISO-8601 timestamp string.');
  }
  const iso = parsed.toISOString(); // YYYY-MM-DDTHH:mm:ss.sssZ
  return `${iso.slice(0, -1)}000Z`;
}

function stableSortValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => stableSortValue(item));
  }
  if (value !== null && typeof value === 'object') {
    const obj = value as Record<string, unknown>;
    const sorted: Record<string, unknown> = {};
    for (const key of Object.keys(obj).sort()) {
      sorted[key] = stableSortValue(obj[key]);
    }
    return sorted;
  }
  return value;
}

function canonicalJsonSha256(obj: Record<string, unknown>): string {
  const compact = JSON.stringify(stableSortValue(obj));
  return crypto.createHash('sha256').update(Buffer.from(compact, 'utf8')).digest('hex');
}

function cleanEntities(entities: string[] | undefined): string[] {
  if (!entities) {
    return [];
  }
  return entities
    .map((item) => item.trim())
    .filter((item) => item.length > 0)
    .map((item) => item.slice(0, 64));
}

function collapseWhitespace(value: string): string {
  return value.trim().replace(/\s+/g, ' ');
}

function b64UrlEncode(buf: Buffer): string {
  return buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

function safeJsonObject(raw: string): Record<string, unknown> | null {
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

function extractErrorMessage(chunks: Buffer[], statusCode: number | undefined): string {
  const obj = safeJsonObject(Buffer.concat(chunks).toString('utf8'));
  const detail = obj?.['detail'];
  if (typeof detail === 'object' && detail !== null && !Array.isArray(detail)) {
    const msg = (detail as Record<string, unknown>)['message'];
    if (typeof msg === 'string' && msg.trim().length > 0) {
      return msg;
    }
  } else if (typeof detail === 'string' && detail.trim().length > 0) {
    return detail;
  }
  return `Memory service failed with HTTP ${String(statusCode ?? 'unknown')}.`;
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function mapMemoryResponse(raw: Record<string, unknown>): MemoryItemPayload {
  const provRaw = isPlainRecord(raw['provenance']) ? raw['provenance'] : {};
  const rawEntities = Array.isArray(raw['entities']) ? raw['entities'] : [];

  return {
    id: asString(raw['id']),
    category: asString(raw['category'], 'other') as MemoryCategory,
    content: asString(raw['content']),
    entities: rawEntities.filter((item): item is string => typeof item === 'string'),
    isPinned: Boolean(raw['is_pinned']),
    confidence: typeof raw['confidence'] === 'number' ? raw['confidence'] : 1.0,
    status: asString(raw['status'], 'active') as MemoryStatus,
    sensitivity: asString(raw['sensitivity'], 'normal'),
    expiresAt: typeof raw['expires_at'] === 'string' ? raw['expires_at'] : null,
    lastRecalledAt: typeof raw['last_recalled_at'] === 'string' ? raw['last_recalled_at'] : null,
    createdAt: asString(raw['created_at']),
    updatedAt: asString(raw['updated_at']),
    provenance: {
      sourceConversationId:
        typeof provRaw['source_conversation_id'] === 'string'
          ? provRaw['source_conversation_id']
          : null,
      sourceMessageId:
        typeof provRaw['source_message_id'] === 'string' ? provRaw['source_message_id'] : null,
      approvalSource: asString(provRaw['approval_source'], 'user_confirmed'),
    },
  };
}

/**
 * Electron Main Memory Bridge & Single-Use Cryptographic Approval Issuer.
 * Never exposes bearer tokens, approval signing secrets, or raw approval headers to Renderer.
 */
export class MainMemoryBridge {
  private readonly getConnection: () => SidecarConnectionConfig | null;
  private readonly confirmMemoryAction: MemoryConfirmationHandler;
  private readonly approvalTtlSeconds: number;
  private readonly mainSessionId: string;

  public constructor(options: MainMemoryBridgeOptions) {
    this.getConnection = options.getConnection;
    this.confirmMemoryAction = options.confirmMemoryAction;
    this.approvalTtlSeconds = options.approvalTtlSeconds ?? 60;
    this.mainSessionId = assertValidMainSessionId(options.sessionIdentity.sessionId);
  }

  public getMainSessionId(): string {
    return this.mainSessionId;
  }

  /**
   * Issues a cryptographically random 256-bit single-use HMAC-signed approval header
   * strictly inside Electron Main memory.
   */
  public issueApprovalToken(params: {
    approvalSecret: string;
    operation: MemoryApprovalOperation;
    memoryId: string | null;
    payloadHash: string;
    sessionId?: string;
    ttlSeconds?: number;
  }): string {
    const issuedAt = Math.floor(Date.now() / 1000);
    const ttl = params.ttlSeconds ?? this.approvalTtlSeconds;
    const envelope = {
      expires_at: issuedAt + ttl,
      issued_at: issuedAt,
      memory_id: params.memoryId,
      op: params.operation,
      payload_hash: params.payloadHash,
      session_id: params.sessionId ?? this.mainSessionId,
      token_id: crypto.randomBytes(32).toString('hex'),
      v: 1,
    };
    const envelopeB64 = b64UrlEncode(
      Buffer.from(JSON.stringify(stableSortValue(envelope)), 'utf8')
    );
    const signature = crypto
      .createHmac('sha256', Buffer.from(params.approvalSecret, 'utf8'))
      .update(envelopeB64, 'ascii')
      .digest('hex');
    return `${envelopeB64}.${signature}`;
  }

  private requireConnection(): { port: number; token: string; approvalSecret: string } {
    const conn = this.getConnection();
    if (!conn || !conn.approvalSecret) {
      throw new Error('Local AI sidecar memory boundary is not ready.');
    }
    return { port: conn.port, token: conn.token, approvalSecret: conn.approvalSecret };
  }

  private async requestJson(params: {
    method: 'GET' | 'POST' | 'PATCH' | 'DELETE';
    path: string;
    body?: Record<string, unknown>;
    extraHeaders?: Record<string, string>;
  }): Promise<Record<string, unknown>> {
    const conn = this.requireConnection();
    const payloadStr = params.body !== undefined ? JSON.stringify(params.body) : undefined;
    const headers: Record<string, string | number> = {
      Accept: 'application/json',
      Authorization: `Bearer ${conn.token}`,
      Connection: 'close',
      'X-Saarthi-Session-Id': this.mainSessionId,
      ...(params.extraHeaders ?? {}),
    };
    if (payloadStr !== undefined) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = Buffer.byteLength(payloadStr, 'utf8');
    }

    return new Promise<Record<string, unknown>>((resolve, reject) => {
      const req = http.request(
        {
          hostname: '127.0.0.1',
          port: conn.port,
          path: params.path,
          method: params.method,
          agent: false,
          timeout: 15_000,
          headers,
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (chunk: Buffer) => chunks.push(chunk));
          res.on('end', () => {
            const status = res.statusCode ?? 0;
            if (status < 200 || status >= 300) {
              reject(new Error(extractErrorMessage(chunks, res.statusCode)));
              return;
            }
            const parsed = safeJsonObject(Buffer.concat(chunks).toString('utf8'));
            if (!parsed) {
              reject(new Error('Memory service returned malformed JSON response.'));
              return;
            }
            resolve(parsed);
          });
        }
      );

      req.on('timeout', () => {
        req.destroy();
        reject(new Error('Memory service request timed out.'));
      });
      req.on('error', () => {
        reject(new Error('Unable to reach local AI sidecar memory service.'));
      });
      if (payloadStr !== undefined) {
        req.write(payloadStr);
      }
      req.end();
    });
  }

  public async createMemory(input: MemoryCreateInput): Promise<MemoryItemPayload> {
    const conn = this.requireConnection();
    const category = normalizeMemoryCategory(input.category);
    const content = collapseWhitespace(input.content);
    const entities = cleanEntities(input.entities);
    const expiresAt = normalizeUtcIso(input.expiresAt);
    const confidence = input.confidence ?? 1.0;
    const isPinned = Boolean(input.isPinned);
    // Electron Main authoritatively sets approvalSource; Renderer never controls provenance.
    const approvalSource = 'manual' as const;
    const sensitiveAck = Boolean(input.sensitiveConsentAcknowledged);
    const sourceConversationId = input.sourceConversationId ?? null;
    const sourceMessageId = input.sourceMessageId ?? null;

    // Require genuine Electron Main confirmation — never trust Renderer booleans.
    const approved = await this.confirmMemoryAction({
      operation: 'create',
      category,
      contentPreview: content.slice(0, 120),
    });
    if (!approved) {
      throw new Error('Memory creation cancelled: user confirmation denied in Electron Main.');
    }

    const payloadHash = canonicalJsonSha256({
      approval_source: approvalSource,
      category,
      confidence: confidence.toFixed(4),
      content,
      entities,
      expires_at: expiresAt,
      is_pinned: isPinned,
      sensitive_consent_acknowledged: sensitiveAck,
      source_conversation_id: sourceConversationId,
      source_message_id: sourceMessageId,
    });

    const approvalToken = this.issueApprovalToken({
      approvalSecret: conn.approvalSecret,
      operation: 'create',
      memoryId: null,
      payloadHash,
    });

    const wireBody: Record<string, unknown> = {
      category,
      content,
      entities,
      is_pinned: isPinned,
      confidence,
      authorization: {
        approval_source: approvalSource,
        explicit_user_confirmed: false,
        sensitive_consent_acknowledged: sensitiveAck,
      },
    };
    if (sourceConversationId !== null) {
      wireBody['source_conversation_id'] = sourceConversationId;
    }
    if (sourceMessageId !== null) {
      wireBody['source_message_id'] = sourceMessageId;
    }
    if (expiresAt !== null) {
      wireBody['expires_at'] = expiresAt;
    }

    const res = await this.requestJson({
      method: 'POST',
      path: '/api/v1/memories',
      body: wireBody,
      extraHeaders: { 'X-Saarthi-Approval-Token': approvalToken },
    });
    return mapMemoryResponse(res);
  }

  public async updateMemory(input: MemoryUpdateInput): Promise<MemoryItemPayload> {
    const conn = this.requireConnection();
    const memoryId = input.memoryId.trim();

    const approved = await this.confirmMemoryAction({
      operation: 'update',
      memoryId,
      ...(input.category !== undefined
        ? { category: normalizeMemoryCategory(input.category) }
        : {}),
      ...(input.content !== undefined
        ? { contentPreview: collapseWhitespace(input.content).slice(0, 120) }
        : {}),
    });
    if (!approved) {
      throw new Error('Memory update cancelled: user confirmation denied in Electron Main.');
    }

    const wireBody: Record<string, unknown> = {};
    const hashObj: Record<string, unknown> = { memory_id: memoryId };

    if (input.category !== undefined) {
      const normCat = normalizeMemoryCategory(input.category);
      wireBody['category'] = normCat;
      hashObj['category'] = normCat;
    }
    if (input.content !== undefined) {
      const normContent = collapseWhitespace(input.content);
      wireBody['content'] = normContent;
      hashObj['content'] = normContent;
    }
    if (input.entities !== undefined) {
      const cleaned = cleanEntities(input.entities);
      wireBody['entities'] = cleaned;
      hashObj['entities'] = cleaned;
    }
    if (input.isPinned !== undefined) {
      wireBody['is_pinned'] = input.isPinned;
      hashObj['is_pinned'] = input.isPinned;
    }
    if (input.status !== undefined) {
      wireBody['status'] = input.status;
      hashObj['status'] = input.status;
    }
    if (input.expiresAt !== undefined) {
      const normExpiry = normalizeUtcIso(input.expiresAt);
      wireBody['expires_at'] = normExpiry;
      hashObj['expires_at'] = normExpiry;
    }
    if (input.clearExpiresAt !== undefined) {
      wireBody['clear_expires_at'] = input.clearExpiresAt;
      hashObj['clear_expires_at'] = input.clearExpiresAt;
    }
    if (input.sensitiveConsentAcknowledged !== undefined) {
      wireBody['sensitive_consent_acknowledged'] = input.sensitiveConsentAcknowledged;
      hashObj['sensitive_consent_acknowledged'] = input.sensitiveConsentAcknowledged;
    }

    const payloadHash = canonicalJsonSha256(hashObj);
    const approvalToken = this.issueApprovalToken({
      approvalSecret: conn.approvalSecret,
      operation: 'update',
      memoryId,
      payloadHash,
    });

    const res = await this.requestJson({
      method: 'PATCH',
      path: `/api/v1/memories/${encodeURIComponent(memoryId)}`,
      body: wireBody,
      extraHeaders: { 'X-Saarthi-Approval-Token': approvalToken },
    });
    return mapMemoryResponse(res);
  }

  public async deleteMemory(input: MemoryDeleteInput): Promise<MemoryDeleteResult> {
    const conn = this.requireConnection();
    const memoryId = input.memoryId.trim();

    const approved = await this.confirmMemoryAction({
      operation: 'delete',
      memoryId,
    });
    if (!approved) {
      throw new Error('Memory deletion cancelled: user confirmation denied in Electron Main.');
    }

    const payloadHash = canonicalJsonSha256({ memory_id: memoryId, op: 'delete' });
    const approvalToken = this.issueApprovalToken({
      approvalSecret: conn.approvalSecret,
      operation: 'delete',
      memoryId,
      payloadHash,
    });

    const res = await this.requestJson({
      method: 'DELETE',
      path: `/api/v1/memories/${encodeURIComponent(memoryId)}`,
      extraHeaders: { 'X-Saarthi-Approval-Token': approvalToken },
    });
    return {
      id: asString(res['id'], memoryId),
      deleted: Boolean(res['deleted']),
    };
  }

  public async getMemory(memoryId: string): Promise<MemoryItemPayload> {
    const res = await this.requestJson({
      method: 'GET',
      path: `/api/v1/memories/${encodeURIComponent(memoryId.trim())}`,
    });
    return mapMemoryResponse(res);
  }

  public async listMemories(input: MemoryListInput = {}): Promise<MemoryListPayload> {
    const query = new URLSearchParams();
    if (input.category !== undefined && input.category !== null) {
      query.set('category', normalizeMemoryCategory(input.category));
    }
    if (input.status !== undefined && input.status !== null) {
      query.set('status', input.status);
    }
    if (input.page !== undefined) {
      query.set('page', String(input.page));
    }
    if (input.pageSize !== undefined) {
      query.set('page_size', String(input.pageSize));
    }
    const qs = query.toString();
    const res = await this.requestJson({
      method: 'GET',
      path: `/api/v1/memories${qs ? `?${qs}` : ''}`,
    });
    const rawItems = Array.isArray(res['items']) ? res['items'] : [];
    return {
      items: rawItems
        .filter(
          (item): item is Record<string, unknown> =>
            typeof item === 'object' && item !== null && !Array.isArray(item)
        )
        .map(mapMemoryResponse),
      page: typeof res['page'] === 'number' ? res['page'] : 1,
      pageSize: typeof res['page_size'] === 'number' ? res['page_size'] : 20,
      total: typeof res['total'] === 'number' ? res['total'] : 0,
      totalPages: typeof res['total_pages'] === 'number' ? res['total_pages'] : 0,
    };
  }

  public async searchMemories(input: MemorySearchInput): Promise<MemorySearchPayload> {
    const body: Record<string, unknown> = {
      query: input.query.trim(),
    };
    if (input.category !== undefined && input.category !== null) {
      body['category'] = normalizeMemoryCategory(input.category);
    }
    if (input.status !== undefined && input.status !== null) {
      body['status'] = input.status;
    }
    if (input.limit !== undefined) {
      body['limit'] = input.limit;
    }
    const res = await this.requestJson({
      method: 'POST',
      path: '/api/v1/memories/search',
      body,
    });
    const rawHits = Array.isArray(res['items']) ? res['items'] : [];
    const hitRecords = rawHits.filter(isPlainRecord);
    const items: MemorySearchPayload['items'] = [];
    for (const hit of hitRecords) {
      const memRaw = hit['memory'];
      if (isPlainRecord(memRaw)) {
        items.push({
          memory: mapMemoryResponse(memRaw),
          relevanceScore: typeof hit['relevance_score'] === 'number' ? hit['relevance_score'] : 0,
        });
      }
    }
    return {
      query: asString(res['query'], input.query),
      items,
      totalReturned: typeof res['total_returned'] === 'number' ? res['total_returned'] : 0,
    };
  }

  public async listProposals(): Promise<MemoryProposalListPayload> {
    const res = await this.requestJson({
      method: 'GET',
      path: '/api/v1/memories/proposals',
    });
    const rawItems = Array.isArray(res['items']) ? res['items'] : [];
    const items: MemoryProposalPayload[] = rawItems.filter(isPlainRecord).map((raw) => {
      const rawEntities = Array.isArray(raw['entities']) ? raw['entities'] : [];
      return {
        proposalId: asString(raw['proposal_id']),
        category: asString(raw['category'], 'other') as MemoryCategory,
        content: asString(raw['content']),
        entities: rawEntities.filter((e): e is string => typeof e === 'string'),
        confidence: typeof raw['confidence'] === 'number' ? raw['confidence'] : 0.9,
        reason: asString(raw['reason']),
        sourceTurnId: asString(raw['source_turn_id']),
        sourceConversationId:
          typeof raw['source_conversation_id'] === 'string' ? raw['source_conversation_id'] : null,
        sourceMessageId:
          typeof raw['source_message_id'] === 'string' ? raw['source_message_id'] : null,
        createdAt: asString(raw['created_at']),
        status: 'pending',
      };
    });
    return {
      items,
      total: typeof res['total'] === 'number' ? res['total'] : items.length,
    };
  }

  public async approveProposal(input: MemoryProposalApproveInput): Promise<MemoryItemPayload> {
    const conn = this.requireConnection();
    const proposalId = input.proposalId.trim();
    const listRes = await this.listProposals();
    const proposal = listRes.items.find((p) => p.proposalId === proposalId);
    if (!proposal) {
      throw new Error(`Pending proposal '${proposalId}' was not found or expired.`);
    }

    const category =
      input.category !== undefined ? normalizeMemoryCategory(input.category) : proposal.category;
    const content =
      input.content !== undefined ? collapseWhitespace(input.content) : proposal.content;
    const entities =
      input.entities !== undefined ? cleanEntities(input.entities) : proposal.entities;
    const isPinned = Boolean(input.isPinned);
    const expiresAt = normalizeUtcIso(input.expiresAt);

    const approved = await this.confirmMemoryAction({
      operation: 'create',
      category,
      contentPreview: content.slice(0, 120),
    });
    if (!approved) {
      throw new Error('Proposal approval cancelled: user confirmation denied in Electron Main.');
    }

    const payloadHash = canonicalJsonSha256({
      approval_source: 'user_confirmed',
      category,
      confidence: proposal.confidence.toFixed(4),
      content,
      entities,
      expires_at: expiresAt,
      is_pinned: isPinned,
      sensitive_consent_acknowledged: false,
      source_conversation_id: proposal.sourceConversationId,
      source_message_id: proposal.sourceMessageId,
    });

    const approvalToken = this.issueApprovalToken({
      approvalSecret: conn.approvalSecret,
      operation: 'create',
      memoryId: null,
      payloadHash,
    });

    const wireBody: Record<string, unknown> = {
      is_pinned: isPinned,
    };
    if (input.category !== undefined) {
      wireBody['category'] = category;
    }
    if (input.content !== undefined) {
      wireBody['content'] = content;
    }
    if (input.entities !== undefined) {
      wireBody['entities'] = entities;
    }
    if (expiresAt !== null) {
      wireBody['expires_at'] = expiresAt;
    }

    const res = await this.requestJson({
      method: 'POST',
      path: `/api/v1/memories/proposals/${encodeURIComponent(proposalId)}/approve`,
      body: wireBody,
      extraHeaders: { 'X-Saarthi-Approval-Token': approvalToken },
    });
    return mapMemoryResponse(res);
  }

  public async dismissProposal(proposalId: string): Promise<MemoryDeleteResult> {
    const cleanId = proposalId.trim();
    const res = await this.requestJson({
      method: 'DELETE',
      path: `/api/v1/memories/proposals/${encodeURIComponent(cleanId)}`,
    });
    return {
      id: asString(res['id'], cleanId),
      deleted: Boolean(res['deleted']),
    };
  }
}
