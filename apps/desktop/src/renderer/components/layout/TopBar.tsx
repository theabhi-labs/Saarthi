import type { ReactElement } from 'react';
import { RefreshCw, ShieldCheck, Sparkles } from 'lucide-react';
import type {
  AiProviderStatusPayload,
  BackendHealthStatus,
  SidecarStatusPayload,
} from '@shared/contracts';
import type { NavSectionId } from '@renderer/types/ui';
import { Badge } from '@renderer/components/common/Badge';

const SECTION_TITLES: Record<NavSectionId, { title: string; subtitle: string }> = {
  home: { title: 'Home Dashboard', subtitle: 'Saarthi Desktop & AI Brain Foundation' },
  assistant: {
    title: 'Assistant Workspace',
    subtitle: 'Authenticated AI Streaming & Visual Voice States',
  },
  conversations: {
    title: 'Conversations',
    subtitle: 'Local SQLite History Archive (Coming in Phase 5)',
  },
  tasks: {
    title: 'Tasks & Approvals',
    subtitle: 'Agent Plan & Approval Cards (Coming in Phase 6)',
  },
  files: { title: 'Files', subtitle: 'Workspace-Scoped Document Access (Coming in Phase 6)' },
  automations: {
    title: 'Automations',
    subtitle: 'Browser & Windows UIA Workflows (Coming in Phase 6–8)',
  },
  memory: {
    title: 'Long-Term Memory',
    subtitle: 'SQLite FTS5 Memory Inspector (Coming in Phase 5)',
  },
  settings: { title: 'Settings', subtitle: 'Preferences, AI Status, Privacy & Info' },
};

interface TopBarProps {
  activeSection: NavSectionId;
  backendHealth: BackendHealthStatus | null;
  sidecarStatus?: SidecarStatusPayload | null;
  aiStatus?: AiProviderStatusPayload | null;
  isCheckingBackend: boolean;
  onRefreshHealth: () => void;
  onOpenOnboarding: () => void;
}

export function TopBar({
  activeSection,
  backendHealth,
  sidecarStatus = null,
  aiStatus = null,
  isCheckingBackend,
  onRefreshHealth,
  onOpenOnboarding,
}: TopBarProps): ReactElement {
  const meta = SECTION_TITLES[activeSection];
  const isHealthy = backendHealth?.reachable === true;
  const isFailed = sidecarStatus?.state === 'failed';
  const isStarting = sidecarStatus?.state === 'starting' || sidecarStatus?.state === 'restarting';

  const statusTone = isHealthy ? 'emerald' : isFailed ? 'amber' : 'neutral';
  const statusDot = isHealthy ? 'bg-emerald-400' : isFailed ? 'bg-amber-400' : 'bg-slate-400';
  const statusText = isHealthy
    ? aiStatus?.status === 'ready'
      ? 'Sidecar • Gemini'
      : aiStatus?.status === 'mock_mode'
        ? 'Sidecar • Mock'
        : 'Sidecar Online'
    : isFailed
      ? 'Sidecar Failed'
      : isStarting
        ? 'Sidecar Starting'
        : 'UI Standalone';

  return (
    <header className="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-surface)]/85 px-5 backdrop-blur-xs">
      <div className="min-w-0">
        <h1 className="truncate text-sm font-semibold text-[var(--text-primary)]">{meta.title}</h1>
        <p className="truncate text-xs text-[var(--text-muted)]">{meta.subtitle}</p>
      </div>

      <div className="flex items-center gap-2.5">
        <Badge tone={statusTone}>
          <span className={`h-2 w-2 rounded-full ${statusDot}`} aria-hidden="true" />
          {statusText}
        </Badge>

        <button
          type="button"
          onClick={onRefreshHealth}
          disabled={isCheckingBackend}
          aria-label="Check local backend status"
          title="Check local backend status"
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${isCheckingBackend ? 'animate-spin' : ''}`}
            aria-hidden={true}
          />
          <span className="hidden sm:inline">Status</span>
        </button>

        <button
          type="button"
          onClick={onOpenOnboarding}
          aria-label="Open welcome guide"
          title="Open welcome guide"
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
          <Sparkles className="h-3.5 w-3.5 text-[var(--accent-cyan)]" aria-hidden={true} />
          <span className="hidden md:inline">Guide</span>
        </button>

        <span
          className="hidden items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-1 text-[11px] text-[var(--text-muted)] lg:inline-flex"
          title="Sandboxed Renderer with contextIsolation enabled"
        >
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" aria-hidden={true} />
          Isolated
        </span>
      </div>
    </header>
  );
}
