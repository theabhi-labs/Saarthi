import { useState, type ReactElement, type SyntheticEvent } from 'react';
import {
  Activity,
  ArrowUpRight,
  Bot,
  CheckCircle2,
  Clock,
  Cpu,
  MessageSquare,
  Mic,
  Send,
  Shield,
} from 'lucide-react';
import type {
  AiProviderStatusPayload,
  AppRuntimeInfo,
  BackendHealthStatus,
  SidecarStatusPayload,
} from '@shared/contracts';
import type { NavSectionId } from '@renderer/types/ui';
import { Badge } from '@renderer/components/common/Badge';

interface HomeDashboardProps {
  appInfo: AppRuntimeInfo | null;
  backendHealth: BackendHealthStatus | null;
  sidecarStatus?: SidecarStatusPayload | null;
  aiStatus?: AiProviderStatusPayload | null;
  onQuickPrompt: (prompt: string) => void;
  onNavigate: (section: NavSectionId) => void;
}

const DEMO_RECENT_CONVERSATIONS = [
  {
    id: 'demo-1',
    title: 'Hinglish Notes Summary Workflow',
    note: 'Sample preview item — persisted history launches in Phase 4/5',
  },
  {
    id: 'demo-2',
    title: 'Quarterly Invoice Check (Draft)',
    note: 'Sample preview item — browser/file workflows launch in Phase 6',
  },
];

const DEMO_TASKS_OVERVIEW = [
  {
    id: 'task-demo-1',
    title: 'Workspace Folder Grant & File Read',
    tier: 'Tier 0–2 Approval Model (Preview)',
    status: 'Not Scheduled (Phase 6)',
  },
  {
    id: 'task-demo-2',
    title: 'Isolated Browser Form Draft',
    tier: 'Tier 2–3 Approval Gate (Preview)',
    status: 'Not Scheduled (Phase 6)',
  },
];

export function HomeDashboard({
  appInfo,
  backendHealth,
  sidecarStatus = null,
  aiStatus = null,
  onQuickPrompt,
  onNavigate,
}: HomeDashboardProps): ReactElement {
  const [quickInput, setQuickInput] = useState('');

  const handleSubmit = (event: SyntheticEvent): void => {
    event.preventDefault();
    const trimmed = quickInput.trim();
    if (!trimmed) {
      return;
    }
    setQuickInput('');
    onQuickPrompt(trimmed);
  };

  const backendReachable = backendHealth?.reachable === true;
  const aiReady = aiStatus?.ready === true;
  const engineLabel =
    aiStatus !== null && aiReady
      ? aiStatus.provider === 'mock'
        ? `Backend Mock (${aiStatus.defaultModel})`
        : `Gemini (${aiStatus.defaultModel})`
      : aiStatus?.status === 'missing_credentials'
        ? 'Credentials Not Set'
        : sidecarStatus?.state === 'starting' || sidecarStatus?.state === 'restarting'
          ? 'Sidecar Starting...'
          : 'Standalone / Mock';

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      {/* Welcome & Identity Hero */}
      <section
        aria-labelledby="welcome-heading"
        className="relative overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-gradient-to-br from-[var(--bg-surface)] via-[var(--bg-surface)] to-[var(--bg-elevated)] p-6 shadow-[var(--shadow-card)]"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="cyan">Saarthi • AI Brain Foundation</Badge>
              <Badge tone={aiReady ? 'emerald' : 'neutral'}>{engineLabel}</Badge>
            </div>
            <h2
              id="welcome-heading"
              className="text-2xl font-semibold tracking-tight text-[var(--text-primary)]"
            >
              Welcome to Saarthi
            </h2>
            <p className="max-w-2xl text-sm leading-relaxed text-[var(--text-secondary)]">
              Your Personal AI Operating Assistant. Text conversations support English, Hindi, and
              Hinglish through the authenticated local Python AI sidecar. Voice audio, SQLite
              memory, and automation tools connect in Phases 5–8.
            </p>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70 px-4 py-3 text-right">
            <div className="text-[11px] tracking-wider text-[var(--text-muted)] uppercase">
              Assistant Engine
            </div>
            <div className="mt-1 flex items-center justify-end gap-1.5 text-sm font-medium text-[var(--text-primary)]">
              <Bot className="h-4 w-4 text-[var(--accent-cyan)]" aria-hidden="true" />
              {engineLabel}
            </div>
          </div>
        </div>

        {/* Prominent Conversation Launch Input */}
        <form onSubmit={handleSubmit} className="mt-6">
          <label htmlFor="home-quick-prompt" className="sr-only">
            Start a preview conversation with Saarthi
          </label>
          <div className="flex flex-col gap-2.5 sm:flex-row">
            <input
              id="home-quick-prompt"
              type="text"
              value={quickInput}
              onChange={(event) => {
                setQuickInput(event.target.value);
              }}
              placeholder="Try a mock prompt (e.g., 'Namaste Saarthi, kya haal hai?')..."
              className="flex-1 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-4 py-3 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
            <button
              type="submit"
              disabled={!quickInput.trim()}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-cyan-500 to-blue-600 px-5 py-3 text-sm font-semibold text-slate-950 transition-opacity hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Send className="h-4 w-4" aria-hidden="true" />
              Send to Assistant
            </button>
          </div>
        </form>
      </section>

      {/* Quick Action Cards */}
      <section aria-label="Quick actions" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <button
          type="button"
          onClick={() => {
            onNavigate('assistant');
          }}
          className="group rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)]"
        >
          <div className="flex items-center justify-between">
            <Bot className="h-5 w-5 text-[var(--accent-cyan)]" aria-hidden="true" />
            <ArrowUpRight className="h-4 w-4 text-[var(--text-muted)] group-hover:text-[var(--accent-cyan)]" />
          </div>
          <div className="mt-3 text-sm font-semibold text-[var(--text-primary)]">
            Assistant Chat
          </div>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            Open isolated mock chat workspace.
          </p>
        </button>

        <button
          type="button"
          onClick={() => {
            onNavigate('assistant');
          }}
          className="group rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)]"
        >
          <div className="flex items-center justify-between">
            <Mic className="h-5 w-5 text-[var(--accent-blue)]" aria-hidden="true" />
            <ArrowUpRight className="h-4 w-4 text-[var(--text-muted)] group-hover:text-[var(--accent-cyan)]" />
          </div>
          <div className="mt-3 text-sm font-semibold text-[var(--text-primary)]">
            Voice UI States
          </div>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            Preview Saarthi orb states (no real audio).
          </p>
        </button>

        <button
          type="button"
          onClick={() => {
            onNavigate('tasks');
          }}
          className="group rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)]"
        >
          <div className="flex items-center justify-between">
            <Shield className="h-5 w-5 text-emerald-400" aria-hidden="true" />
            <Badge tone="neutral">Phase 6</Badge>
          </div>
          <div className="mt-3 text-sm font-semibold text-[var(--text-primary)]">
            Tasks & Approvals
          </div>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            Inspect planned approval-gated workflows.
          </p>
        </button>

        <button
          type="button"
          onClick={() => {
            onNavigate('settings');
          }}
          className="group rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)]"
        >
          <div className="flex items-center justify-between">
            <Cpu className="h-5 w-5 text-amber-400" aria-hidden="true" />
            <ArrowUpRight className="h-4 w-4 text-[var(--text-muted)] group-hover:text-[var(--accent-cyan)]" />
          </div>
          <div className="mt-3 text-sm font-semibold text-[var(--text-primary)]">
            Preferences & Privacy
          </div>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            Theme, reduced motion & Saarthi details.
          </p>
        </button>
      </section>

      {/* Lower Grid: Demo Previews + Honest System Status */}
      <div className="grid gap-5 lg:grid-cols-3">
        {/* Recent Conversations (Demo) */}
        <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <MessageSquare className="h-4 w-4 text-[var(--accent-cyan)]" aria-hidden="true" />
              Recent Conversations
            </h3>
            <Badge tone="amber">Demo Data</Badge>
          </div>
          <ul className="mt-4 space-y-2.5">
            {DEMO_RECENT_CONVERSATIONS.map((item) => (
              <li
                key={item.id}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3"
              >
                <div className="text-sm font-medium text-[var(--text-primary)]">{item.title}</div>
                <div className="mt-1 text-xs text-[var(--text-muted)]">{item.note}</div>
              </li>
            ))}
          </ul>
        </section>

        {/* Tasks Overview (Placeholder) */}
        <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <Clock className="h-4 w-4 text-[var(--accent-blue)]" aria-hidden="true" />
              Tasks Overview
            </h3>
            <Badge tone="amber">Placeholder</Badge>
          </div>
          <ul className="mt-4 space-y-2.5">
            {DEMO_TASKS_OVERVIEW.map((task) => (
              <li
                key={task.id}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3"
              >
                <div className="text-sm font-medium text-[var(--text-primary)]">{task.title}</div>
                <div className="mt-1 flex items-center justify-between text-xs text-[var(--text-muted)]">
                  <span>{task.tier}</span>
                  <span>{task.status}</span>
                </div>
              </li>
            ))}
          </ul>
        </section>

        {/* Honest System Status */}
        <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <Activity className="h-4 w-4 text-emerald-400" aria-hidden="true" />
              System Status
            </h3>
            <Badge tone={backendReachable ? 'emerald' : 'neutral'}>
              {backendReachable ? 'Sidecar Connected' : 'Standalone UI'}
            </Badge>
          </div>

          <dl className="mt-4 space-y-2.5 text-xs">
            <div className="flex items-center justify-between rounded-lg bg-[var(--bg-elevated)] px-3 py-2">
              <dt className="text-[var(--text-muted)]">Desktop Shell</dt>
              <dd className="flex items-center gap-1 font-medium text-emerald-400">
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                Active ({appInfo?.appVersion ?? '0.1.0'})
              </dd>
            </div>
            <div className="flex items-center justify-between rounded-lg bg-[var(--bg-elevated)] px-3 py-2">
              <dt className="text-[var(--text-muted)]">Python FastAPI Sidecar</dt>
              <dd className="font-medium text-[var(--text-secondary)]">
                {backendHealth?.reachable === true
                  ? `Healthy (${backendHealth.version ?? 'ok'})`
                  : 'Not running / Unconnected'}
              </dd>
            </div>
            <div className="flex items-center justify-between rounded-lg bg-[var(--bg-elevated)] px-3 py-2">
              <dt className="text-[var(--text-muted)]">AI Brain Provider</dt>
              <dd className="font-medium text-[var(--text-secondary)]">
                {aiStatus
                  ? `${aiStatus.provider} (${aiStatus.status})`
                  : 'Standalone / Browser Preview'}
              </dd>
            </div>
            <div className="flex items-center justify-between rounded-lg bg-[var(--bg-elevated)] px-3 py-2">
              <dt className="text-[var(--text-muted)]">Voice Audio / SQLite Memory</dt>
              <dd className="font-medium text-[var(--text-muted)]">Not wired yet (Phase 5)</dd>
            </div>
            <div className="flex items-center justify-between rounded-lg bg-[var(--bg-elevated)] px-3 py-2">
              <dt className="text-[var(--text-muted)]">Host Memory</dt>
              <dd className="font-medium text-[var(--text-secondary)]">
                {appInfo ? `${String(appInfo.totalRamGb)} GB RAM` : '8 GB Baseline Target'}
              </dd>
            </div>
          </dl>
        </section>
      </div>
    </div>
  );
}
