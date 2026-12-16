import type { ComponentType, ReactElement } from 'react';
import {
  Bot,
  Brain,
  CheckSquare,
  FolderKanban,
  Home,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Workflow,
} from 'lucide-react';
import type { NavSectionId } from '@renderer/types/ui';

export interface NavItemConfig {
  id: NavSectionId;
  label: string;
  icon: ComponentType<{ className?: string; 'aria-hidden'?: boolean }>;
  isPlaceholder: boolean;
}

export const NAV_ITEMS: NavItemConfig[] = [
  { id: 'home', label: 'Home', icon: Home, isPlaceholder: false },
  { id: 'assistant', label: 'Assistant', icon: Bot, isPlaceholder: false },
  { id: 'conversations', label: 'Conversations', icon: MessageSquare, isPlaceholder: true },
  { id: 'tasks', label: 'Tasks', icon: CheckSquare, isPlaceholder: true },
  { id: 'files', label: 'Files', icon: FolderKanban, isPlaceholder: true },
  { id: 'automations', label: 'Automations', icon: Workflow, isPlaceholder: true },
  { id: 'memory', label: 'Memory', icon: Brain, isPlaceholder: true },
  { id: 'settings', label: 'Settings', icon: Settings, isPlaceholder: false },
];

interface SidebarProps {
  activeSection: NavSectionId;
  collapsed: boolean;
  onSelectSection: (section: NavSectionId) => void;
  onToggleCollapse: () => void;
}

export function Sidebar({
  activeSection,
  collapsed,
  onSelectSection,
  onToggleCollapse,
}: SidebarProps): ReactElement {
  return (
    <aside
      aria-label="Primary Navigation"
      data-collapsed={collapsed ? 'true' : 'false'}
      className={`flex shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] transition-[width] duration-200 ${
        collapsed ? 'w-[72px]' : 'w-60'
      }`}
    >
      <div className="flex h-14 items-center justify-between border-b border-[var(--border-subtle)] px-3.5">
        {!collapsed ? (
          <div className="flex items-center gap-2.5 overflow-hidden">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-cyan-400 to-blue-600 text-xs font-bold text-slate-950 shadow-sm">
              S
            </div>
            <div className="truncate">
              <div className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                Saarthi
              </div>
              <div className="text-[10px] tracking-wider text-[var(--accent-cyan)] uppercase">
                AI Assistant
              </div>
            </div>
          </div>
        ) : (
          <div
            className="mx-auto flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-cyan-400 to-blue-600 text-xs font-bold text-slate-950"
            aria-label="Saarthi"
          >
            S
          </div>
        )}
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-2.5 py-3" aria-label="Saarthi sections">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeSection === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onSelectSection(item.id);
              }}
              aria-current={isActive ? 'page' : undefined}
              aria-label={collapsed ? item.label : undefined}
              title={collapsed ? item.label : undefined}
              className={`group flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors ${
                isActive
                  ? 'border border-[var(--border-strong)] bg-[var(--accent-soft)] text-[var(--accent-cyan)]'
                  : 'border border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]'
              } ${collapsed ? 'justify-center px-2' : 'justify-between'}`}
            >
              <span className="flex items-center gap-3 truncate">
                <Icon className="h-4 w-4 shrink-0" aria-hidden={true} />
                {!collapsed ? <span className="truncate">{item.label}</span> : null}
              </span>
              {!collapsed && item.isPlaceholder ? (
                <span className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                  Soon
                </span>
              ) : null}
            </button>
          );
        })}
      </nav>

      <div className="border-t border-[var(--border-subtle)] p-2.5">
        <button
          type="button"
          onClick={onToggleCollapse}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar (Ctrl+B)' : 'Collapse sidebar (Ctrl+B)'}
          className={`flex w-full items-center gap-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] ${
            collapsed ? 'justify-center px-2' : ''
          }`}
        >
          {collapsed ? (
            <PanelLeftOpen className="h-4 w-4 shrink-0" aria-hidden={true} />
          ) : (
            <>
              <PanelLeftClose className="h-4 w-4 shrink-0" aria-hidden={true} />
              <span>Collapse Sidebar</span>
            </>
          )}
        </button>
      </div>
    </aside>
  );
}
