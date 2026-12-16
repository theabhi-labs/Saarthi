import http from 'node:http';
import type {
  VoiceCancelAck,
  VoiceCatalogPayload,
  VoiceOption,
  VoiceSynthesizePayload,
  VoiceSynthesizeResult,
  VoiceTranscribePayload,
  VoiceTranscribeResult,
} from '../shared/contracts';
import type { SidecarConnectionConfig } from './sidecar';

interface ActiveVoiceEntry {
  request: http.ClientRequest;
  cancelledByUser: boolean;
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

function extractSafeErrorMessage(chunks: Buffer[], statusCode: number | undefined): string {
  const obj = safeJsonObject(Buffer.concat(chunks).toString('utf-8'));
  const detail = obj?.['detail'];
  if (typeof detail === 'object' && detail !== null && !Array.isArray(detail)) {
    const msg = (detail as Record<string, unknown>)['message'];
    if (typeof msg === 'string' && msg.trim().length > 0) {
      return msg;
    }
  } else if (typeof detail === 'string' && detail.trim().length > 0) {
    return detail;
  }
  return `Voice service failed with HTTP ${String(statusCode ?? 'unknown')}.`;
}

/**
 * Mediates authenticated HTTP voice requests (voices catalog, STT, TTS, cancel)
 * exclusively from Electron Main to the loopback Python FastAPI sidecar.
 */
export class MainVoiceBridge {
  private readonly getConnection: () => SidecarConnectionConfig | null;
  private readonly activeRequests = new Map<string, ActiveVoiceEntry>();

  public constructor(getConnection: () => SidecarConnectionConfig | null) {
    this.getConnection = getConnection;
  }

  public getActiveCount(): number {
    return this.activeRequests.size;
  }

  public async getVoices(): Promise<VoiceCatalogPayload> {
    const conn = this.getConnection();
    if (!conn) {
      return {
        provider: 'unavailable',
        voices: [],
        hindiAvailable: false,
        fallbackNotice: 'Local AI sidecar is not ready yet.',
      };
    }

    return new Promise<VoiceCatalogPayload>((resolve) => {
      const req = http.get(
        {
          hostname: '127.0.0.1',
          port: conn.port,
          path: '/api/v1/voice/voices',
          agent: false,
          timeout: 4000,
          headers: {
            Authorization: `Bearer ${conn.token}`,
            Accept: 'application/json',
            Connection: 'close',
          },
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (c: Buffer) => chunks.push(c));
          res.on('end', () => {
            if (res.statusCode !== 200) {
              resolve({
                provider: 'error',
                voices: [],
                hindiAvailable: false,
                fallbackNotice: extractSafeErrorMessage(chunks, res.statusCode),
              });
              return;
            }
            const parsed = safeJsonObject(Buffer.concat(chunks).toString('utf-8'));
            if (!parsed) {
              resolve({
                provider: 'error',
                voices: [],
                hindiAvailable: false,
                fallbackNotice: 'Voice catalog endpoint returned malformed JSON.',
              });
              return;
            }
            const rawVoices = Array.isArray(parsed['voices']) ? parsed['voices'] : [];
            const voices: VoiceOption[] = rawVoices
              .filter(
                (item): item is Record<string, unknown> =>
                  typeof item === 'object' && item !== null && !Array.isArray(item)
              )
              .map((item) => ({
                id: typeof item['id'] === 'string' ? item['id'] : '',
                name: typeof item['name'] === 'string' ? item['name'] : 'Unknown Voice',
                language: typeof item['language'] === 'string' ? item['language'] : 'en-US',
                gender: typeof item['gender'] === 'string' ? item['gender'] : 'unknown',
                isDefault: Boolean(item['is_default']),
              }))
              .filter((v) => v.id.length > 0);

            resolve({
              provider: typeof parsed['provider'] === 'string' ? parsed['provider'] : 'unknown',
              voices,
              hindiAvailable: Boolean(parsed['hindi_available']),
              fallbackNotice:
                typeof parsed['fallback_notice'] === 'string' ? parsed['fallback_notice'] : null,
            });
          });
        }
      );

      req.on('timeout', () => {
        req.destroy();
        resolve({
          provider: 'unavailable',
          voices: [],
          hindiAvailable: false,
          fallbackNotice: 'Timed out querying local OS speech voices.',
        });
      });
      req.on('error', () => {
        resolve({
          provider: 'unavailable',
          voices: [],
          hindiAvailable: false,
          fallbackNotice: 'Local AI sidecar unreachable when listing voices.',
        });
      });
    });
  }

  public async transcribe(payload: VoiceTranscribePayload): Promise<VoiceTranscribeResult> {
    const conn = this.getConnection();
    if (!conn) {
      throw new Error('Local AI sidecar is not running. Start sidecar before using voice input.');
    }
    if (this.activeRequests.has(payload.sessionId)) {
      throw new Error('A transcription request for this voice session is already active.');
    }

    const bodyJson = JSON.stringify({
      session_id: payload.sessionId,
      audio_base64: payload.audioBase64,
      mime_type: payload.mimeType,
      duration_ms: payload.durationMs,
      language: payload.language,
    });

    return new Promise<VoiceTranscribeResult>((resolve, reject) => {
      const req = http.request(
        {
          hostname: '127.0.0.1',
          port: conn.port,
          path: '/api/v1/voice/transcribe',
          method: 'POST',
          agent: false,
          timeout: 30_000,
          headers: {
            'Content-Type': 'application/json',
            'Content-Length': Buffer.byteLength(bodyJson, 'utf-8'),
            Accept: 'application/json',
            Authorization: `Bearer ${conn.token}`,
            Connection: 'close',
          },
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (c: Buffer) => chunks.push(c));
          res.on('end', () => {
            const entry = this.activeRequests.get(payload.sessionId);
            this.activeRequests.delete(payload.sessionId);
            if (entry?.cancelledByUser) {
              reject(new Error('Voice transcription cancelled.'));
              return;
            }
            if (res.statusCode !== 200) {
              reject(new Error(extractSafeErrorMessage(chunks, res.statusCode)));
              return;
            }
            const parsed = safeJsonObject(Buffer.concat(chunks).toString('utf-8'));
            if (!parsed || typeof parsed['transcript'] !== 'string') {
              reject(new Error('Invalid STT response from local AI sidecar.'));
              return;
            }
            resolve({
              sessionId:
                typeof parsed['session_id'] === 'string' ? parsed['session_id'] : payload.sessionId,
              transcript: parsed['transcript'],
              languageDetected:
                typeof parsed['language_detected'] === 'string'
                  ? parsed['language_detected']
                  : payload.language,
              provider: typeof parsed['provider'] === 'string' ? parsed['provider'] : 'gemini',
              model: typeof parsed['model'] === 'string' ? parsed['model'] : 'unknown',
              durationMs:
                typeof parsed['duration_ms'] === 'number'
                  ? parsed['duration_ms']
                  : payload.durationMs,
            });
          });
        }
      );

      const entry: ActiveVoiceEntry = { request: req, cancelledByUser: false };
      this.activeRequests.set(payload.sessionId, entry);

      req.on('timeout', () => {
        this.activeRequests.delete(payload.sessionId);
        req.destroy();
        reject(new Error('Speech transcription request timed out.'));
      });
      req.on('error', () => {
        this.activeRequests.delete(payload.sessionId);
        if (entry.cancelledByUser) {
          reject(new Error('Voice transcription cancelled.'));
        } else {
          reject(new Error('Connection to local voice service failed during transcription.'));
        }
      });

      req.write(bodyJson);
      req.end();
    });
  }

  public async synthesize(payload: VoiceSynthesizePayload): Promise<VoiceSynthesizeResult> {
    const conn = this.getConnection();
    if (!conn) {
      throw new Error('Local AI sidecar is not ready for speech synthesis.');
    }
    const key = `${payload.sessionId}:tts`;
    if (this.activeRequests.has(key)) {
      throw new Error('A speech synthesis request is already in progress.');
    }

    const bodyJson = JSON.stringify({
      session_id: payload.sessionId,
      text: payload.text,
      ...(payload.voiceId !== undefined ? { voice_id: payload.voiceId } : {}),
      language_hint: payload.languageHint,
      speed: payload.speed,
    });

    return new Promise<VoiceSynthesizeResult>((resolve, reject) => {
      const req = http.request(
        {
          hostname: '127.0.0.1',
          port: conn.port,
          path: '/api/v1/voice/synthesize',
          method: 'POST',
          agent: false,
          timeout: 15_000,
          headers: {
            'Content-Type': 'application/json',
            'Content-Length': Buffer.byteLength(bodyJson, 'utf-8'),
            Accept: 'application/json',
            Authorization: `Bearer ${conn.token}`,
            Connection: 'close',
          },
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (c: Buffer) => chunks.push(c));
          res.on('end', () => {
            const entry = this.activeRequests.get(key);
            this.activeRequests.delete(key);
            if (entry?.cancelledByUser) {
              reject(new Error('Speech synthesis cancelled.'));
              return;
            }
            if (res.statusCode !== 200) {
              reject(new Error(extractSafeErrorMessage(chunks, res.statusCode)));
              return;
            }
            const parsed = safeJsonObject(Buffer.concat(chunks).toString('utf-8'));
            if (!parsed || typeof parsed['audio_base64'] !== 'string') {
              reject(new Error('Invalid TTS response from local AI sidecar.'));
              return;
            }
            resolve({
              sessionId:
                typeof parsed['session_id'] === 'string' ? parsed['session_id'] : payload.sessionId,
              audioBase64: parsed['audio_base64'],
              mimeType: 'audio/wav',
              voiceId: typeof parsed['voice_id'] === 'string' ? parsed['voice_id'] : '',
              voiceName:
                typeof parsed['voice_name'] === 'string' ? parsed['voice_name'] : 'Default',
              voiceLanguage:
                typeof parsed['voice_language'] === 'string' ? parsed['voice_language'] : 'en-US',
              provider:
                typeof parsed['provider'] === 'string' ? parsed['provider'] : 'windows-oncore',
              fallbackUsed: Boolean(parsed['fallback_used']),
              fallbackReason:
                typeof parsed['fallback_reason'] === 'string' ? parsed['fallback_reason'] : null,
            });
          });
        }
      );

      const entry: ActiveVoiceEntry = { request: req, cancelledByUser: false };
      this.activeRequests.set(key, entry);

      req.on('timeout', () => {
        this.activeRequests.delete(key);
        req.destroy();
        reject(new Error('Speech synthesis request timed out.'));
      });
      req.on('error', () => {
        this.activeRequests.delete(key);
        if (entry.cancelledByUser) {
          reject(new Error('Speech synthesis cancelled.'));
        } else {
          reject(new Error('Connection to local voice service failed during synthesis.'));
        }
      });

      req.write(bodyJson);
      req.end();
    });
  }

  public async cancelSession(sessionId: string): Promise<VoiceCancelAck> {
    let hadLocal = false;
    for (const key of [sessionId, `${sessionId}:tts`]) {
      const entry = this.activeRequests.get(key);
      if (entry) {
        hadLocal = true;
        entry.cancelledByUser = true;
        this.activeRequests.delete(key);
        entry.request.destroy();
      }
    }

    const conn = this.getConnection();
    if (!conn) {
      return { sessionId, cancelled: hadLocal };
    }

    const backendCancelled = await new Promise<boolean>((resolve) => {
      const req = http.request(
        {
          hostname: '127.0.0.1',
          port: conn.port,
          path: `/api/v1/voice/${encodeURIComponent(sessionId)}/cancel`,
          method: 'POST',
          agent: false,
          timeout: 1500,
          headers: {
            Authorization: `Bearer ${conn.token}`,
            Accept: 'application/json',
            Connection: 'close',
          },
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (c: Buffer) => chunks.push(c));
          res.on('end', () => {
            if (res.statusCode !== 200) {
              resolve(hadLocal);
              return;
            }
            const parsed = safeJsonObject(Buffer.concat(chunks).toString('utf-8'));
            resolve(hadLocal || Boolean(parsed?.['cancelled']));
          });
        }
      );
      req.on('timeout', () => {
        req.destroy();
        resolve(hadLocal);
      });
      req.on('error', () => {
        resolve(hadLocal);
      });
      req.end();
    });

    return { sessionId, cancelled: backendCancelled };
  }

  public cancelAll(): void {
    for (const [key, entry] of this.activeRequests.entries()) {
      entry.cancelledByUser = true;
      this.activeRequests.delete(key);
      entry.request.destroy();
    }
  }
}
