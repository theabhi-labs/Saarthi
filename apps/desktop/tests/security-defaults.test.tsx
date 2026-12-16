import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { PreferencesStore } from '@main/preferences';
import {
  getMainWindowWebPreferences,
  getRendererCspPolicy,
  isAllowedExternalUrl,
  isAllowedNavigationTarget,
  isTrustedIpcSender,
  RENDERER_CSP_POLICY,
  resolveDevServerUrl,
  validatePreferencesPatch,
} from '@main/security';
import { DEFAULT_UI_PREFERENCES } from '@shared/contracts';

describe('Phase 3 Electron & IPC Security Controls', () => {
  const bundledIndex = 'C:\\app\\dist\\renderer\\index.html';

  it('enforces zero-trust Electron BrowserWindow security defaults', () => {
    const prefs = getMainWindowWebPreferences('preload.js');

    expect(prefs.contextIsolation).toBe(true);
    expect(prefs.nodeIntegration).toBe(false);
    expect(prefs.sandbox).toBe(true);
    expect(prefs.webSecurity).toBe(true);
    expect(prefs.allowRunningInsecureContent).toBe(false);
    expect(prefs.experimentalFeatures).toBe(false);
    expect(prefs.preload).toBe('preload.js');
  });

  it('defines a strict CSP policy disallowing eval and external scripts', () => {
    expect(RENDERER_CSP_POLICY).toContain("script-src 'self'");
    expect(RENDERER_CSP_POLICY).toContain("object-src 'none'");
    expect(RENDERER_CSP_POLICY).not.toContain('unsafe-eval');
    expect(getRendererCspPolicy(null)).toBe(RENDERER_CSP_POLICY);
    expect(getRendererCspPolicy('http://127.0.0.1:5173')).toContain('ws://127.0.0.1:5173');
  });

  it('restricts dev server URLs to unpackaged loopback HTTP origins only', () => {
    expect(resolveDevServerUrl('http://127.0.0.1:5173', false)).toBe('http://127.0.0.1:5173');
    expect(resolveDevServerUrl('http://localhost:5173/extra', false)).toBe('http://localhost:5173');
    expect(resolveDevServerUrl('http://127.0.0.1:5173', true)).toBeNull();
    expect(resolveDevServerUrl('https://evil.example.com', false)).toBeNull();
    expect(resolveDevServerUrl('http://192.168.1.50:5173', false)).toBeNull();
  });

  it('blocks navigation origin prefix bypasses and arbitrary file:// URLs', () => {
    expect(
      isAllowedNavigationTarget('http://127.0.0.1:5173/', 'http://127.0.0.1:5173', bundledIndex)
    ).toBe(true);
    expect(
      isAllowedNavigationTarget('http://127.0.0.1:51739/', 'http://127.0.0.1:5173', bundledIndex)
    ).toBe(false);
    expect(
      isAllowedNavigationTarget(
        'http://127.0.0.1:5173.evil.com/',
        'http://127.0.0.1:5173',
        bundledIndex
      )
    ).toBe(false);
    expect(
      isAllowedNavigationTarget('https://example.com', 'http://127.0.0.1:5173', bundledIndex)
    ).toBe(false);

    expect(
      isAllowedNavigationTarget('file:///C:/app/dist/renderer/index.html', null, bundledIndex)
    ).toBe(true);
    expect(isAllowedNavigationTarget('file:///C:/Windows/win.ini', null, bundledIndex)).toBe(false);
  });

  it('validates IPC sender origin strictly', () => {
    expect(isTrustedIpcSender(undefined, 'http://127.0.0.1:5173', bundledIndex)).toBe(false);
    expect(
      isTrustedIpcSender('https://evil.example.com', 'http://127.0.0.1:5173', bundledIndex)
    ).toBe(false);
    expect(isTrustedIpcSender('file:///C:/evil.html', null, bundledIndex)).toBe(false);
    expect(
      isTrustedIpcSender('http://127.0.0.1:5173/', 'http://127.0.0.1:5173', bundledIndex)
    ).toBe(true);
    expect(isTrustedIpcSender('file:///C:/app/dist/renderer/index.html', null, bundledIndex)).toBe(
      true
    );
  });

  it('rejects invalid IPC preferences payloads and unknown keys', () => {
    expect(() => validatePreferencesPatch(null)).toThrow();
    expect(() => validatePreferencesPatch(['dark'])).toThrow();
    expect(() => validatePreferencesPatch({ apiKey: 'secret' })).toThrow();
    expect(() => validatePreferencesPatch({ theme: 'neon' })).toThrow();
    expect(() => validatePreferencesPatch({ sidebarCollapsed: 'yes' })).toThrow();
    expect(() => validatePreferencesPatch({ reducedMotionMode: 'invalid' })).toThrow();

    expect(validatePreferencesPatch({ theme: 'light', sidebarCollapsed: true })).toEqual({
      theme: 'light',
      sidebarCollapsed: true,
    });
  });

  it('restricts external URLs to allowlisted HTTPS hosts only', () => {
    expect(isAllowedExternalUrl('https://ai.google.dev/docs')).toBe(true);
    expect(isAllowedExternalUrl('http://ai.google.dev/docs')).toBe(false);
    expect(isAllowedExternalUrl('https://evil.example.com')).toBe(false);
    expect(isAllowedExternalUrl('file:///C:/Windows/notepad.exe')).toBe(false);
    expect(isAllowedExternalUrl('javascript:alert(1)')).toBe(false);
  });

  it('persists non-sensitive UI preferences cleanly and recovers from corrupt JSON', async () => {
    const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'saarthi-prefs-'));
    try {
      const store = new PreferencesStore(tmpDir);
      expect(await store.load()).toEqual(DEFAULT_UI_PREFERENCES);

      const updated = await store.update({ theme: 'light', onboardingCompleted: true });
      expect(updated.theme).toBe('light');
      expect(updated.onboardingCompleted).toBe(true);

      const reloaded = new PreferencesStore(tmpDir);
      expect(await reloaded.load()).toEqual(updated);

      await fs.writeFile(path.join(tmpDir, 'ui-preferences.json'), '{corrupt json', 'utf-8');
      const fallback = new PreferencesStore(tmpDir);
      expect(await fallback.load()).toEqual(DEFAULT_UI_PREFERENCES);
    } finally {
      await fs.rm(tmpDir, { recursive: true, force: true });
    }
  });

  it('never leaks backend bearer tokens, Gemini API keys, or direct Google API URLs in preload/renderer', async () => {
    const preloadSrc = await fs.readFile(
      path.resolve(__dirname, '../src/preload/index.ts'),
      'utf-8'
    );
    expect(preloadSrc).not.toContain('SAARTHI_AUTH_TOKEN');
    expect(preloadSrc).not.toContain('GEMINI_API_KEY');
    expect(preloadSrc).not.toContain('getBackendBootstrap');
    expect(preloadSrc).not.toContain('authToken');

    const chatServiceSrc = await fs.readFile(
      path.resolve(__dirname, '../src/renderer/services/chatService.ts'),
      'utf-8'
    );
    expect(chatServiceSrc).not.toContain('generativelanguage.googleapis.com');
    expect(chatServiceSrc).not.toContain('GEMINI_API_KEY');
    expect(chatServiceSrc).not.toContain('SAARTHI_AUTH_TOKEN');
  });
});
