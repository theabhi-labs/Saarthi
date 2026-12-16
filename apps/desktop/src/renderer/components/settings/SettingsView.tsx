import type { ComponentType, ReactElement } from 'react';
import {
  Bot,
  Eye,
  Info,
  Lock,
  Mic,
  Palette,
  RotateCcw,
  Settings2,
  ShieldCheck,
} from 'lucide-react';
import type {
  AiProviderStatusPayload,
  AppRuntimeInfo,
  ReducedMotionMode,
  SidecarStatusPayload,
  ThemeMode,
  UiPreferences,
} from '@shared/contracts';
import type { SettingsTabId } from '@renderer/types/ui';
import { Badge } from '@renderer/components/common/Badge';

interface SettingsViewProps {
  activeTab: SettingsTabId;
  preferences: UiPreferences;
  appInfo: AppRuntimeInfo | null;
  aiStatus?: AiProviderStatusPayload | null;
  sidecarStatus?: SidecarStatusPayload | null;
  isRestartingSidecar?: boolean;
  onSelectTab: (tab: SettingsTabId) => void;
  onUpdatePreferences: (patch: Partial<UiPreferences>) => void;
  onReplayOnboarding: () => void;
  onRestartSidecar?: () => void;
}

const SETTINGS_TABS: Array<{
  id: SettingsTabId;
  label: string;
  icon: ComponentType<{ className?: string; 'aria-hidden'?: boolean }>;
  placeholder?: boolean;
}> = [
  { id: 'general', label: 'General', icon: Settings2 },
  { id: 'appearance', label: 'Appearance', icon: Palette },
  { id: 'ai-providers', label: 'AI Providers', icon: Bot, placeholder: true },
  { id: 'voice', label: 'Voice', icon: Mic, placeholder: true },
  { id: 'privacy', label: 'Privacy', icon: Eye },
  { id: 'permissions', label: 'Permissions', icon: Lock },
  { id: 'about', label: 'About Saarthi', icon: Info },
];

export function SettingsView({
  activeTab,
  preferences,
  appInfo,
  aiStatus = null,
  sidecarStatus = null,
  isRestartingSidecar = false,
  onSelectTab,
  onUpdatePreferences,
  onReplayOnboarding,
  onRestartSidecar,
}: SettingsViewProps): ReactElement {
  return (
    <div className="mx-auto grid max-w-5xl gap-5 md:grid-cols-[220px_1fr]">
      <nav
        aria-label="Settings sections"
        className="space-y-1 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2.5 self-start"
      >
        {SETTINGS_TABS.map((tab) => {
          const Icon = tab.icon;
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                onSelectTab(tab.id);
              }}
              aria-current={active ? 'page' : undefined}
              className={`flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-sm font-medium transition-colors ${
                active
                  ? 'border border-[var(--border-strong)] bg-[var(--accent-soft)] text-[var(--accent-cyan)]'
                  : 'border border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]'
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="h-4 w-4 shrink-0" aria-hidden={true} />
                <span>{tab.label}</span>
              </span>
              {tab.placeholder ? (
                <span className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]">
                  Soon
                </span>
              ) : null}
            </button>
          );
        })}
      </nav>

      <section
        aria-label="Settings panel"
        className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 shadow-[var(--shadow-card)]"
      >
        {activeTab === 'general' ? (
          <div className="space-y-5">
            <div>
              <h2 className="text-lg font-semibold text-[var(--text-primary)]">General</h2>
              <p className="mt-1 text-sm text-[var(--text-secondary)]">
                Desktop shell navigation and welcome-guide preferences.
              </p>
            </div>

            <div className="flex items-center justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4">
              <div>
                <div className="text-sm font-medium text-[var(--text-primary)]">
                  Collapsed Sidebar by Default
                </div>
                <div className="text-xs text-[var(--text-muted)]">
                  Keep navigation compact on smaller laptop displays (Ctrl+B).
                </div>
              </div>
              <input
                type="checkbox"
                aria-label="Collapsed Sidebar by Default"
                checked={preferences.sidebarCollapsed}
                onChange={(event) => {
                  onUpdatePreferences({ sidebarCollapsed: event.target.checked });
                }}
                className="h-4 w-4 accent-cyan-400"
              />
            </div>

            <div className="flex items-center justify-between rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4">
              <div>
                <div className="text-sm font-medium text-[var(--text-primary)]">
                  First-Launch Welcome Guide
                </div>
                <div className="text-xs text-[var(--text-muted)]">
                  Reopen the Saarthi Phase 3 onboarding walkthrough.
                </div>
              </div>
              <button
                type="button"
                onClick={onReplayOnboarding}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)]"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                Replay Guide
              </button>
            </div>
          </div>
        ) : null}

        {activeTab === 'appearance' ? (
          <div className="space-y-5">
            <div>
              <h2 className="text-lg font-semibold text-[var(--text-primary)]">Appearance</h2>
              <p className="mt-1 text-sm text-[var(--text-secondary)]">
                Dark-first interface with lightweight transitions and reduced-motion controls.
              </p>
            </div>

            <div className="space-y-2">
              <div className="text-sm font-medium text-[var(--text-primary)]">Color Theme</div>
              <div
                className="grid gap-2.5 sm:grid-cols-2"
                role="radiogroup"
                aria-label="Color Theme"
              >
                {(['dark', 'light'] as ThemeMode[]).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    role="radio"
                    aria-checked={preferences.theme === mode}
                    onClick={() => {
                      onUpdatePreferences({ theme: mode });
                    }}
                    className={`rounded-xl border px-4 py-3 text-left text-sm font-medium capitalize ${
                      preferences.theme === mode
                        ? 'border-[var(--border-strong)] bg-[var(--accent-soft)] text-[var(--accent-cyan)]'
                        : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]'
                    }`}
                  >
                    {mode} Mode {mode === 'dark' ? '(Default)' : ''}
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-2">
              <label
                htmlFor="reduced-motion-select"
                className="block text-sm font-medium text-[var(--text-primary)]"
              >
                Motion & Animations
              </label>
              <select
                id="reduced-motion-select"
                value={preferences.reducedMotionMode}
                onChange={(event) => {
                  onUpdatePreferences({
                    reducedMotionMode: event.target.value as ReducedMotionMode,
                  });
                }}
                className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 text-sm text-[var(--text-primary)]"
              >
                <option value="system">Follow Windows System Setting (Recommended)</option>
                <option value="always">Always Reduce Motion</option>
                <option value="off">Allow Subtle Transitions</option>
              </select>
            </div>
          </div>
        ) : null}

        {activeTab === 'ai-providers' ? (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-[var(--text-primary)]">AI Providers</h2>
              <Badge tone={aiStatus?.ready ? 'emerald' : 'amber'}>
                {aiStatus?.ready ? 'Sidecar Configured' : 'Environment Managed'}
              </Badge>
            </div>
            <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
              AI requests run exclusively through the authenticated local Python sidecar. No API
              keys are accepted, stored, or visible in Electron Renderer while credential ownership
              (`OQ-01`) remains pending owner decision.
            </p>
            <dl className="grid gap-2.5 text-xs sm:grid-cols-2">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Active Provider</dt>
                <dd className="mt-1 font-medium text-[var(--text-primary)]">
                  {aiStatus?.provider ?? 'unavailable'} ({aiStatus?.status ?? 'disconnected'})
                </dd>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Configured Model</dt>
                <dd className="mt-1 font-medium text-[var(--text-primary)]">
                  {aiStatus?.defaultModel ?? 'gemini-3.5-flash-lite'}
                </dd>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Sidecar State</dt>
                <dd className="mt-1 font-medium text-[var(--text-primary)]">
                  {sidecarStatus?.state ?? 'standalone'} (restarts:{' '}
                  {String(sidecarStatus?.restartCount ?? 0)})
                </dd>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Status Detail</dt>
                <dd className="mt-1 font-medium text-[var(--text-secondary)]">
                  {aiStatus?.message ??
                    'Configure the Gemini credential in your ignored local backend environment.'}
                </dd>
              </div>
            </dl>
            {onRestartSidecar ? (
              <div className="flex justify-end">
                <button
                  type="button"
                  disabled={isRestartingSidecar}
                  onClick={onRestartSidecar}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] disabled:opacity-50"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  {isRestartingSidecar ? 'Restarting Sidecar...' : 'Restart AI Sidecar'}
                </button>
              </div>
            ) : null}
          </div>
        ) : null}

        {activeTab === 'voice' ? (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-[var(--text-primary)]">Voice</h2>
              <Badge tone="amber">Placeholder (Phase 4+)</Badge>
            </div>
            <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
              Audio input/output endpoint selection, Push-to-Talk shortcuts, and Gemini Live API
              streaming are not implemented in Phase 3.
            </p>
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 text-xs text-[var(--text-muted)]">
              Zero microphone streams are opened during Phase 3. Visual orb state previews are
              available inside the Assistant workspace.
            </div>
          </div>
        ) : null}

        {activeTab === 'privacy' ? (
          <div className="space-y-4">
            <h2 className="text-lg font-semibold text-[var(--text-primary)]">Privacy</h2>
            <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
              Saarthi is designed around local-first data ownership and explicit cloud disclosures.
            </p>
            <ul className="space-y-2.5 text-sm text-[var(--text-secondary)]">
              <li className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <strong className="text-[var(--text-primary)]">Phase 3 Persistence Scope:</strong>{' '}
                Only non-sensitive UI preferences (theme, sidebar state, onboarding status) are
                saved locally in Electron userData.
              </li>
              <li className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <strong className="text-[var(--text-primary)]">Zero Cloud Transfers Yet:</strong>{' '}
                Chat messages in Phase 3 stay strictly in temporary in-memory mock state and are
                never uploaded or written to disk.
              </li>
            </ul>
          </div>
        ) : null}

        {activeTab === 'permissions' ? (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-[var(--text-primary)]">Permissions</h2>
              <Badge tone="emerald">
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                Zero-Trust Renderer
              </Badge>
            </div>
            <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
              Workspace folder grants, browser automation domains, and Risk Tier 0–3 execution
              approvals will be managed here in Phase 6.
            </p>
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 text-xs leading-relaxed text-[var(--text-muted)]">
              Active Phase 3 Electron Security: `contextIsolation: true`, `nodeIntegration: false`,
              `sandbox: true`, strict CSP, and origin-checked typed IPC channels.
            </div>
          </div>
        ) : null}

        {activeTab === 'about' ? (
          <div className="space-y-4">
            <h2 className="text-lg font-semibold text-[var(--text-primary)]">About Saarthi</h2>
            <p className="text-sm text-[var(--text-secondary)]">
              <strong>Saarthi</strong> — Your Personal AI Operating Assistant.
            </p>
            <dl className="grid gap-2.5 text-xs sm:grid-cols-2">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Application Version</dt>
                <dd className="mt-1 font-medium text-[var(--text-primary)]">
                  {appInfo?.appVersion ?? '0.1.0-phase3'}
                </dd>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Platform</dt>
                <dd className="mt-1 font-medium text-[var(--text-primary)]">
                  {appInfo?.platform ?? 'win32'}
                </dd>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Milestone</dt>
                <dd className="mt-1 font-medium text-[var(--text-primary)]">
                  Phase 3: Desktop App & UI Foundation
                </dd>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
                <dt className="text-[var(--text-muted)]">Architecture Baseline</dt>
                <dd className="mt-1 font-medium text-[var(--text-primary)]">
                  Electron Main ↔ Preload ↔ Sandboxed React
                </dd>
              </div>
            </dl>
          </div>
        ) : null}
      </section>
    </div>
  );
}
