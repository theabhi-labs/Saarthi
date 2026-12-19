import { spawn, execFile, type ChildProcess } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import type { SidecarLifecycleState, SidecarStatusPayload } from '../shared/contracts';
import { checkLocalBackendHealth } from './backendHealth';
import { validateAndResolveDataDir } from './security';

export interface SidecarConnectionConfig {
  port: number;
  token: string;
  approvalSecret?: string;
}

export interface SidecarProcessHandle {
  pid: number | undefined;
  stdout: NodeJS.ReadableStream | null;
  stderr: NodeJS.ReadableStream | null;
  once: (event: 'exit' | 'error', listener: (...args: unknown[]) => void) => void;
  kill: (signal?: NodeJS.Signals | number) => boolean;
}

export interface SidecarStopResult {
  graceful: boolean;
  forcedFallback: boolean;
}

export interface SidecarSupervisorOptions {
  backendDir?: string;
  pythonExecutable?: string;
  dataDir?: string;
  startupTimeoutMs?: number;
  gracefulShutdownTimeoutMs?: number;
  maxRestartsInWindow?: number;
  restartWindowMs?: number;
  restartBaseDelayMs?: number;
  isPackaged?: boolean;
  resourcesPath?: string;
  onStatusChange?: (status: SidecarStatusPayload) => void;
  beforeStop?: () => Promise<void> | void;
  requestShutdown?: (port: number, token: string) => Promise<boolean>;
  spawnProcess?: (
    command: string,
    args: string[],
    options: {
      cwd: string;
      env: NodeJS.ProcessEnv;
    }
  ) => SidecarProcessHandle;
  killProcessTree?: (pid: number) => Promise<void>;
  probeHealth?: (port: number) => Promise<boolean>;
  generateToken?: () => string;
}

interface ReadyHandshake {
  status?: unknown;
  port?: unknown;
}

export function scrubSensitiveOutput(text: string): string {
  return text
    .replace(/Bearer\s+[A-Za-z0-9._-]+/gi, 'Bearer [REDACTED]')
    .replace(/(AIza|AQ\.)[0-9A-Za-z\-_]{10,}/g, '[REDACTED_KEY]')
    .replace(
      /(SAARTHI_AUTH_TOKEN|SAARTHI_APPROVAL_SECRET|GEMINI_API_KEY)\s*=\s*\S+/gi,
      '$1=[REDACTED]'
    );
}

export function generateSessionAuthToken(): string {
  return crypto.randomBytes(32).toString('hex');
}

export function resolveBackendPaths(options?: {
  backendDir?: string;
  pythonExecutable?: string;
  isPackaged?: boolean;
  resourcesPath?: string;
}): { backendDir: string; pythonExecutable: string } {
  const envBackendDir = options?.backendDir ?? process.env['SAARTHI_BACKEND_DIR'];
  const backendDir = envBackendDir
    ? path.resolve(envBackendDir)
    : options?.isPackaged && options.resourcesPath
      ? path.resolve(options.resourcesPath, 'backend')
      : path.resolve(__dirname, '../../../backend');

  const envPython = options?.pythonExecutable ?? process.env['SAARTHI_PYTHON_EXE'];
  if (envPython) {
    return { backendDir, pythonExecutable: path.resolve(envPython) };
  }

  const venvPython =
    process.platform === 'win32'
      ? path.join(backendDir, '.venv', 'Scripts', 'python.exe')
      : path.join(backendDir, '.venv', 'bin', 'python');

  return {
    backendDir,
    pythonExecutable: fs.existsSync(venvPython) ? venvPython : 'python',
  };
}

async function defaultKillProcessTree(pid: number): Promise<void> {
  if (process.platform === 'win32') {
    await new Promise<void>((resolve) => {
      execFile('taskkill.exe', ['/PID', String(pid), '/T', '/F'], () => {
        resolve();
      });
    });
    return;
  }

  try {
    process.kill(pid, 'SIGTERM');
  } catch {
    // Process already exited.
  }
}

async function defaultRequestShutdown(port: number, token: string): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port,
        path: '/api/v1/system/shutdown',
        method: 'POST',
        agent: false,
        timeout: 1500,
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'application/json',
          Connection: 'close',
        },
      },
      (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      }
    );

    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
    req.on('error', () => {
      resolve(false);
    });
    req.end();
  });
}

function defaultSpawnProcess(
  command: string,
  args: string[],
  options: { cwd: string; env: NodeJS.ProcessEnv }
): SidecarProcessHandle {
  const child: ChildProcess = spawn(command, args, {
    cwd: options.cwd,
    env: options.env,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  return child as unknown as SidecarProcessHandle;
}

/**
 * Supervises the local Python FastAPI sidecar from Electron Main.
 * Holds the 256-bit bearer token and ephemeral loopback port exclusively in Main memory.
 */
export class SidecarSupervisor {
  private readonly startupTimeoutMs: number;
  private readonly gracefulShutdownTimeoutMs: number;
  private readonly maxRestartsInWindow: number;
  private readonly restartWindowMs: number;
  private readonly restartBaseDelayMs: number;
  private readonly backendDirOverride: string | undefined;
  private readonly pythonExeOverride: string | undefined;
  private readonly dataDirOverride: string | undefined;
  private readonly isPackaged: boolean;
  private readonly resourcesPath: string | undefined;
  private readonly onStatusChange: ((status: SidecarStatusPayload) => void) | undefined;
  private readonly beforeStop: (() => Promise<void> | void) | undefined;
  private readonly requestShutdown: NonNullable<SidecarSupervisorOptions['requestShutdown']>;
  private readonly spawnProcess: NonNullable<SidecarSupervisorOptions['spawnProcess']>;
  private readonly killProcessTree: NonNullable<SidecarSupervisorOptions['killProcessTree']>;
  private readonly probeHealth: NonNullable<SidecarSupervisorOptions['probeHealth']>;
  private readonly generateToken: NonNullable<SidecarSupervisorOptions['generateToken']>;

  private child: SidecarProcessHandle | null = null;
  private childExited = true;
  private childExitPromise: Promise<void> | null = null;
  private port: number | null = null;
  private token: string | null = null;
  private approvalSecret: string | null = null;
  private stopping = false;
  private startInFlight: Promise<SidecarStatusPayload> | null = null;
  private stopInFlight: Promise<SidecarStopResult> | null = null;
  private restartTimer: NodeJS.Timeout | null = null;
  private recentExitTimestamps: number[] = [];

  private status: SidecarStatusPayload = {
    state: 'stopped',
    restartCount: 0,
    lastError: null,
    startedAt: null,
    updatedAt: new Date().toISOString(),
  };

  public constructor(options: SidecarSupervisorOptions = {}) {
    this.backendDirOverride = options.backendDir;
    this.pythonExeOverride = options.pythonExecutable;
    this.dataDirOverride = options.dataDir;
    this.startupTimeoutMs = options.startupTimeoutMs ?? 12_000;
    this.gracefulShutdownTimeoutMs = options.gracefulShutdownTimeoutMs ?? 3_000;
    this.maxRestartsInWindow = options.maxRestartsInWindow ?? 3;
    this.restartWindowMs = options.restartWindowMs ?? 60_000;
    this.restartBaseDelayMs = options.restartBaseDelayMs ?? 500;
    this.isPackaged = options.isPackaged ?? false;
    this.resourcesPath = options.resourcesPath;
    this.onStatusChange = options.onStatusChange;
    this.beforeStop = options.beforeStop;
    this.requestShutdown = options.requestShutdown ?? defaultRequestShutdown;
    this.spawnProcess = options.spawnProcess ?? defaultSpawnProcess;
    this.killProcessTree = options.killProcessTree ?? defaultKillProcessTree;
    this.probeHealth =
      options.probeHealth ??
      (async (port: number) => {
        const res = await checkLocalBackendHealth(port);
        return res.reachable;
      });
    this.generateToken = options.generateToken ?? generateSessionAuthToken;
  }

  public getStatus(): SidecarStatusPayload {
    return { ...this.status };
  }

  /**
   * Returns sidecar connection credentials exclusively for Electron Main callers.
   * Rejects callers once shutdown begins or before readiness completes.
   */
  public getConnectionConfig(): SidecarConnectionConfig | null {
    if (
      this.stopping ||
      this.status.state !== 'ready' ||
      this.port === null ||
      this.token === null
    ) {
      return null;
    }
    return {
      port: this.port,
      token: this.token,
      ...(this.approvalSecret !== null ? { approvalSecret: this.approvalSecret } : {}),
    };
  }

  public async start(): Promise<SidecarStatusPayload> {
    if (this.status.state === 'ready' && this.child && this.port !== null && this.token !== null) {
      return this.getStatus();
    }
    if (this.startInFlight) {
      return this.startInFlight;
    }

    this.stopping = false;
    const isRestart = this.status.state === 'restarting';
    this.updateStatus(isRestart ? 'restarting' : 'starting', null);

    this.startInFlight = this.spawnAndWaitForReady()
      .then(() => {
        this.updateStatus('ready', null, new Date().toISOString());
        return this.getStatus();
      })
      .catch(async (error: unknown) => {
        const safeMessage =
          error instanceof Error
            ? scrubSensitiveOutput(error.message)
            : 'Failed to start AI sidecar.';
        await this.forceTerminateActiveChild();
        this.port = null;
        this.token = null;
        this.approvalSecret = null;
        this.updateStatus('failed', safeMessage);
        return this.getStatus();
      })
      .finally(() => {
        this.startInFlight = null;
      });

    return this.startInFlight;
  }

  public async restart(): Promise<SidecarStatusPayload> {
    this.clearRestartTimer();
    this.recentExitTimestamps = [];
    await this.stop();
    this.stopping = false;
    this.updateStatus('restarting', null);
    return this.start();
  }

  /**
   * Ordered 6-step shutdown:
   * 1. Stop accepting new AI requests ('stopping' status -> getConnectionConfig() returns null).
   * 2. Cancel active streams via beforeStop hook.
   * 3. Send authenticated controlled shutdown request to backend.
   * 4. Wait up to gracefulShutdownTimeoutMs for clean process exit.
   * 5. Fall back to process-tree kill only if graceful exit times out or cannot be reached.
   * 6. Clear internal state and mark 'stopped'.
   */
  public async stop(): Promise<SidecarStopResult> {
    if (this.stopInFlight) {
      return this.stopInFlight;
    }

    this.stopInFlight = this.performOrderedStop().finally(() => {
      this.stopInFlight = null;
    });
    return this.stopInFlight;
  }

  private async performOrderedStop(): Promise<SidecarStopResult> {
    // 1. Stop accepting new AI requests immediately.
    this.stopping = true;
    this.clearRestartTimer();
    if (this.status.state !== 'stopped') {
      this.updateStatus('stopping', this.status.lastError);
    }

    const active = this.child;
    const activePort = this.port;
    const activeToken = this.token;
    const exitPromise = this.childExitPromise;

    // 2. Cancel all active client streams before signalling backend exit.
    await this.beforeStop?.();

    let graceful = true;
    let forcedFallback = false;

    if (active && !this.childExited) {
      graceful = false;
      // 3. Initiate authenticated controlled shutdown on the loopback FastAPI sidecar.
      if (activePort !== null && activeToken !== null) {
        let acknowledged = false;
        try {
          acknowledged = await this.requestShutdown(activePort, activeToken);
        } catch {
          acknowledged = false;
        }
        if (acknowledged && exitPromise !== null) {
          // 4. Wait bounded graceful shutdown interval for clean exit.
          graceful = await this.waitForExitWithin(exitPromise, this.gracefulShutdownTimeoutMs);
        }
      }

      // 5. Only force tree-kill (taskkill /T /F) if graceful shutdown failed or timed out.
      if (!graceful && this.isChildAlive()) {
        forcedFallback = true;
        await this.forceTerminateActiveChild();
      }
    }

    // 6. Clear references and transition to stopped.
    this.child = null;
    this.childExitPromise = null;
    this.port = null;
    this.token = null;
    this.approvalSecret = null;
    this.updateStatus('stopped', this.status.lastError);

    return { graceful, forcedFallback };
  }

  private isChildAlive(): boolean {
    return !this.childExited;
  }

  private clearRestartTimer(): void {
    if (this.restartTimer !== null) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
  }

  private updateStatus(
    state: SidecarLifecycleState,
    lastError: string | null,
    startedAt: string | null = this.status.startedAt
  ): void {
    this.status = {
      state,
      restartCount: this.status.restartCount,
      lastError,
      startedAt,
      updatedAt: new Date().toISOString(),
    };
    this.onStatusChange?.(this.getStatus());
  }

  private async waitForExitWithin(exitPromise: Promise<void>, timeoutMs: number): Promise<boolean> {
    if (this.childExited) {
      return true;
    }
    return new Promise<boolean>((resolve) => {
      let finished = false;
      const timer = setTimeout(() => {
        if (!finished) {
          finished = true;
          resolve(this.childExited);
        }
      }, timeoutMs);

      void exitPromise.then(() => {
        if (!finished) {
          finished = true;
          clearTimeout(timer);
          resolve(true);
        }
      });
    });
  }

  private async forceTerminateActiveChild(): Promise<void> {
    const active = this.child;
    if (!active || this.childExited) {
      this.child = null;
      return;
    }
    if (typeof active.pid === 'number' && active.pid > 0) {
      await this.killProcessTree(active.pid);
    } else {
      try {
        active.kill();
      } catch {
        // Ignore already exited child.
      }
    }
    this.childExited = true;
    this.child = null;
  }

  private async spawnAndWaitForReady(): Promise<void> {
    const { backendDir, pythonExecutable } = resolveBackendPaths({
      ...(this.backendDirOverride !== undefined ? { backendDir: this.backendDirOverride } : {}),
      ...(this.pythonExeOverride !== undefined ? { pythonExecutable: this.pythonExeOverride } : {}),
      isPackaged: this.isPackaged,
      ...(this.resourcesPath !== undefined ? { resourcesPath: this.resourcesPath } : {}),
    });

    const sessionToken = this.generateToken();
    const approvalSecret = generateSessionAuthToken();
    this.token = sessionToken;
    this.approvalSecret = approvalSecret;
    this.port = null;

    const childEnv: NodeJS.ProcessEnv = { ...process.env };
    delete childEnv['ELECTRON_RUN_AS_NODE'];
    delete childEnv['SAARTHI_DB_PATH'];
    delete childEnv['SAARTHI_ALLOW_DB_PATH_OVERRIDE'];
    childEnv['SAARTHI_AUTH_TOKEN'] = sessionToken;
    childEnv['SAARTHI_APPROVAL_SECRET'] = approvalSecret;
    childEnv['SAARTHI_BACKEND_PORT'] = '0';
    childEnv['PYTHONUNBUFFERED'] = '1';
    if (this.dataDirOverride !== undefined) {
      childEnv['SAARTHI_DATA_DIR'] = validateAndResolveDataDir(this.dataDirOverride);
    }

    let handle: SidecarProcessHandle;
    try {
      handle = this.spawnProcess(pythonExecutable, ['-m', 'app.runner', '--port', '0'], {
        cwd: backendDir,
        env: childEnv,
      });
    } catch (error) {
      const msg = error instanceof Error ? error.message : 'Unable to launch Python runtime.';
      throw new Error(`Unable to start local AI sidecar: ${msg}`);
    }

    this.child = handle;
    this.childExited = false;
    let resolveExit!: () => void;
    this.childExitPromise = new Promise<void>((resolve) => {
      resolveExit = resolve;
    });

    const recentStderr: string[] = [];

    if (handle.stderr) {
      handle.stderr.on('data', (chunk: Buffer | string) => {
        const cleaned = scrubSensitiveOutput(String(chunk)).trim();
        if (cleaned) {
          recentStderr.push(cleaned);
          if (recentStderr.length > 6) {
            recentStderr.shift();
          }
        }
      });
    }

    const boundPort = await new Promise<number>((resolve, reject) => {
      let stdoutBuffer = '';
      let settled = false;

      const timer = setTimeout(() => {
        if (settled) {
          return;
        }
        settled = true;
        reject(
          new Error(
            `Python AI sidecar timed out after ${String(this.startupTimeoutMs)}ms during startup.`
          )
        );
      }, this.startupTimeoutMs);

      const finishReject = (message: string): void => {
        if (settled) {
          return;
        }
        settled = true;
        clearTimeout(timer);
        reject(new Error(message));
      };

      const finishResolve = (port: number): void => {
        if (settled) {
          return;
        }
        settled = true;
        clearTimeout(timer);
        resolve(port);
      };

      handle.once('error', (err: unknown) => {
        const msg = err instanceof Error ? err.message : 'Sidecar spawn error.';
        finishReject(`Python AI sidecar failed to spawn: ${msg}`);
      });

      handle.once('exit', (code: unknown, signal: unknown) => {
        this.childExited = true;
        resolveExit();
        if (settled) {
          this.handleUnexpectedExit(code, signal);
          return;
        }
        const lastStderrLine = recentStderr.length > 0 ? recentStderr[recentStderr.length - 1] : '';
        const stderrHint = lastStderrLine ? ` (${lastStderrLine})` : '';
        const codeStr =
          typeof code === 'number' || typeof code === 'string' ? String(code) : 'null';
        finishReject(
          `Python AI sidecar exited before becoming ready (code=${codeStr})${stderrHint}.`
        );
      });

      if (!handle.stdout) {
        finishReject('Python AI sidecar stdout pipe is unavailable.');
        return;
      }

      handle.stdout.on('data', (chunk: Buffer | string) => {
        if (settled) {
          return;
        }
        stdoutBuffer += String(chunk);
        const lines = stdoutBuffer.split(/\r?\n/);
        stdoutBuffer = lines.pop() ?? '';

        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith('{')) {
            continue;
          }
          try {
            const parsed = JSON.parse(line) as ReadyHandshake;
            const parsedPort = parsed.port;
            if (
              parsed.status === 'ready' &&
              typeof parsedPort === 'number' &&
              Number.isInteger(parsedPort) &&
              parsedPort >= 1 &&
              parsedPort <= 65535
            ) {
              finishResolve(parsedPort);
              return;
            }
          } catch {
            // Ignore non-JSON stdout noise before handshake.
          }
        }
      });
    });

    this.port = boundPort;

    // Verify loopback HTTP health endpoint answers cleanly before declaring ready.
    const healthy = await this.waitForHealth(boundPort);
    if (!healthy) {
      throw new Error('Python AI sidecar bound a loopback port but failed its health probe.');
    }
  }

  private async waitForHealth(port: number): Promise<boolean> {
    const deadline = Date.now() + Math.min(this.startupTimeoutMs, 5000);
    while (Date.now() < deadline) {
      if (this.stopping) {
        return false;
      }
      if (await this.probeHealth(port)) {
        return true;
      }
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    return false;
  }

  private handleUnexpectedExit(code: unknown, signal: unknown): void {
    if (this.stopping || this.status.state === 'stopped' || this.status.state === 'stopping') {
      return;
    }

    this.child = null;
    this.port = null;
    this.token = null;

    const now = Date.now();
    this.recentExitTimestamps = this.recentExitTimestamps.filter(
      (ts) => now - ts <= this.restartWindowMs
    );
    this.recentExitTimestamps.push(now);

    const codeStr = typeof code === 'number' || typeof code === 'string' ? String(code) : 'null';
    const signalStr = typeof signal === 'string' ? signal : 'null';
    const exitReason = `Python AI sidecar exited unexpectedly (code=${codeStr}, signal=${signalStr}).`;

    if (this.recentExitTimestamps.length > this.maxRestartsInWindow) {
      this.updateStatus(
        'failed',
        `${exitReason} Automatic restarts paused after repeated failures.`
      );
      return;
    }

    this.status = {
      ...this.status,
      restartCount: this.status.restartCount + 1,
    };
    this.updateStatus('restarting', exitReason);

    const delayMs = this.restartBaseDelayMs * 2 ** (this.recentExitTimestamps.length - 1);
    this.clearRestartTimer();
    this.restartTimer = setTimeout(() => {
      this.restartTimer = null;
      if (!this.stopping) {
        void this.start();
      }
    }, delayMs);
  }
}
