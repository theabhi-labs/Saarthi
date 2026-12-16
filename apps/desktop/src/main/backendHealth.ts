import http from 'node:http';
import type { BackendHealthStatus } from '../shared/contracts';

interface RawHealthPayload {
  status?: unknown;
  version?: unknown;
}

/**
 * Checks local Python FastAPI health exclusively from Electron Main (127.0.0.1).
 * Never exposes internal port numbers or raw sockets to Renderer.
 */
export async function checkLocalBackendHealth(port = 8765): Promise<BackendHealthStatus> {
  const checkedAt = new Date().toISOString();
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    return {
      reachable: false,
      status: 'error',
      checkedAt,
      message: 'Invalid local backend port configuration.',
    };
  }

  return new Promise<BackendHealthStatus>((resolve) => {
    const req = http.get(
      {
        hostname: '127.0.0.1',
        port,
        path: '/api/v1/health',
        agent: false,
        timeout: 1500,
        headers: {
          Connection: 'close',
        },
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (chunk: Buffer) => {
          chunks.push(chunk);
        });
        res.on('end', () => {
          if (res.statusCode !== 200) {
            resolve({
              reachable: false,
              status: 'error',
              checkedAt,
              message: `Local backend returned HTTP ${String(res.statusCode ?? 'unknown')}.`,
            });
            return;
          }
          try {
            const body = Buffer.concat(chunks).toString('utf-8');
            const parsed = JSON.parse(body) as RawHealthPayload;
            const version = typeof parsed.version === 'string' ? parsed.version : undefined;
            resolve({
              reachable: parsed.status === 'ok',
              status: parsed.status === 'ok' ? 'healthy' : 'error',
              ...(version !== undefined ? { version } : {}),
              checkedAt,
              message:
                parsed.status === 'ok'
                  ? 'Local Python FastAPI sidecar is reachable.'
                  : 'Unexpected backend health payload.',
            });
          } catch {
            resolve({
              reachable: false,
              status: 'error',
              checkedAt,
              message: 'Local backend returned invalid JSON health payload.',
            });
          }
        });
      }
    );

    req.on('timeout', () => {
      req.destroy();
      resolve({
        reachable: false,
        status: 'unreachable',
        checkedAt,
        message: 'Local backend sidecar is not running (standalone UI mode).',
      });
    });

    req.on('error', () => {
      resolve({
        reachable: false,
        status: 'unreachable',
        checkedAt,
        message: 'Local backend sidecar is not running (standalone UI mode).',
      });
    });
  });
}
