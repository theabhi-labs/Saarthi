// @vitest-environment node
import { execFileSync } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { PassThrough } from 'node:stream';
import { describe, expect, it } from 'vitest';
import { validateAndResolveDataDir } from '@main/security';
import { SidecarSupervisor, type SidecarProcessHandle } from '@main/sidecar';

class FakeSidecarChild extends EventEmitter implements SidecarProcessHandle {
  public pid = 8888;
  public stdout = new PassThrough();
  public stderr = new PassThrough();

  public kill(): boolean {
    return true;
  }
}

describe('Phase 6 Stage 3 Electron Main SAARTHI_DATA_DIR Security & Injection', () => {
  it('validates SAARTHI_DATA_DIR strictly and blocks traversal, relative paths, and OS folders', () => {
    expect(() => validateAndResolveDataDir('')).toThrow();
    expect(() => validateAndResolveDataDir('relative/data/dir')).toThrow();
    expect(() => validateAndResolveDataDir('C:\\Windows\\System32')).toThrow();
    expect(() => validateAndResolveDataDir('C:\\Users\\Demo\\..\\Other')).toThrow();
    expect(() => validateAndResolveDataDir('C:\\Users\\Demo\0bad')).toThrow();

    const tmpBase = fs.mkdtempSync(path.join(os.tmpdir(), 'saarthi-datadir-'));
    try {
      const target = path.join(tmpBase, 'User  With Spaces', 'data');
      const resolved = validateAndResolveDataDir(target);
      expect(fs.existsSync(resolved)).toBe(true);
      expect(fs.statSync(resolved).isDirectory()).toBe(true);

      if (process.platform === 'win32') {
        const realTarget = path.join(tmpBase, 'real_dir');
        const junctionDir = path.join(tmpBase, 'junction_dir');
        fs.mkdirSync(realTarget, { recursive: true });
        execFileSync('cmd.exe', ['/c', 'mklink', '/J', junctionDir, realTarget]);
        expect(() => validateAndResolveDataDir(junctionDir)).toThrow(/junction|symlink/i);
        fs.rmdirSync(junctionDir);
      }
    } finally {
      fs.rmSync(tmpBase, { recursive: true, force: true });
    }
  });

  it('injects validated SAARTHI_DATA_DIR exclusively into Python sidecar environment', async () => {
    const tmpBase = fs.mkdtempSync(path.join(os.tmpdir(), 'saarthi-sidecar-datadir-'));
    const dataDir = path.join(tmpBase, 'Saarthi', 'data');
    let capturedEnv: NodeJS.ProcessEnv = {};
    const fakeChild = new FakeSidecarChild();

    const supervisor = new SidecarSupervisor({
      dataDir,
      startupTimeoutMs: 2000,
      gracefulShutdownTimeoutMs: 200,
      spawnProcess: (_cmd, _args, opts) => {
        capturedEnv = opts.env;
        queueMicrotask(() => {
          fakeChild.stdout.write('{"status":"ready","port":52123}\n');
        });
        return fakeChild;
      },
      probeHealth: (port) => Promise.resolve(port === 52123),
      requestShutdown: () => {
        setTimeout(() => fakeChild.emit('exit', 0, null), 10);
        return Promise.resolve(true);
      },
    });

    const prevDbOverride = process.env['SAARTHI_DB_PATH'];
    process.env['SAARTHI_DB_PATH'] = 'C:\\Temp\\attacker-override.db';

    try {
      const status = await supervisor.start();
      expect(status.state).toBe('ready');
      expect(capturedEnv['SAARTHI_DATA_DIR']).toBe(fs.realpathSync(dataDir));
      expect(capturedEnv['SAARTHI_DB_PATH']).toBeUndefined();
      await supervisor.stop();
    } finally {
      if (prevDbOverride === undefined) {
        delete process.env['SAARTHI_DB_PATH'];
      } else {
        process.env['SAARTHI_DB_PATH'] = prevDbOverride;
      }
      fs.rmSync(tmpBase, { recursive: true, force: true });
    }
  });
});
