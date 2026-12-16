import type { ReactElement, ReactNode } from 'react';
import { ArrowRight, Clock } from 'lucide-react';
import { Badge } from './Badge';

interface ModuleComingSoonViewProps {
  title: string;
  subtitle: string;
  targetPhase: string;
  icon: ReactNode;
  plannedCapabilities: string[];
  securityNote: string;
  onOpenAssistant: () => void;
}

export function ModuleComingSoonView({
  title,
  subtitle,
  targetPhase,
  icon,
  plannedCapabilities,
  securityNote,
  onOpenAssistant,
}: ModuleComingSoonViewProps): ReactElement {
  return (
    <section className="mx-auto max-w-4xl space-y-6" aria-labelledby="coming-soon-heading">
      <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 shadow-[var(--shadow-card)]">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--accent-soft)] p-3 text-[var(--accent-cyan)]">
              {icon}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h1
                  id="coming-soon-heading"
                  className="text-xl font-semibold text-[var(--text-primary)]"
                >
                  {title}
                </h1>
                <Badge tone="amber">
                  <Clock className="h-3 w-3" aria-hidden="true" />
                  Coming Soon ({targetPhase})
                </Badge>
              </div>
              <p className="mt-1.5 text-sm text-[var(--text-secondary)]">{subtitle}</p>
            </div>
          </div>

          <button
            type="button"
            onClick={onOpenAssistant}
            className="inline-flex items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--accent-soft)] px-3.5 py-2 text-sm font-medium text-[var(--accent-cyan)] hover:bg-[var(--accent-cyan)]/20"
          >
            Open Assistant Preview
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-6 grid gap-4 md:grid-cols-2">
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4">
            <h2 className="text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              Not Available Yet in Phase 3
            </h2>
            <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
              This navigation destination is part of the Saarthi desktop shell foundation. The
              underlying engine is intentionally disabled in Phase 3 and will not fabricate results.
            </p>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4">
            <h2 className="text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              Security & Approval Design
            </h2>
            <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
              {securityNote}
            </p>
          </div>
        </div>

        <div className="mt-6">
          <h2 className="text-xs font-semibold tracking-wider text-[var(--text-muted)] uppercase">
            Planned Capabilities
          </h2>
          <ul className="mt-3 grid gap-2 sm:grid-cols-2">
            {plannedCapabilities.map((item) => (
              <li
                key={item}
                className="flex items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)]/60 px-3 py-2 text-sm text-[var(--text-secondary)]"
              >
                <span
                  className="h-1.5 w-1.5 rounded-full bg-[var(--accent-cyan)]"
                  aria-hidden="true"
                />
                {item}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
