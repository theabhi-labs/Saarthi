import type { ReactElement, ReactNode } from 'react';
import { MotionConfig } from 'framer-motion';
import type {
  AiProviderStatusPayload,
  BackendHealthStatus,
  SidecarStatusPayload,
} from '@shared/contracts';
import type { NavSectionId } from '@renderer/types/ui';
import { Sidebar } from '@renderer/components/navigation/Sidebar';
import { TopBar } from './TopBar';

interface AppShellProps {
  activeSection: NavSectionId;
  sidebarCollapsed: boolean;
  reducedMotion: boolean;
  backendHealth: BackendHealthStatus | null;
  sidecarStatus?: SidecarStatusPayload | null;
  aiStatus?: AiProviderStatusPayload | null;
  isCheckingBackend: boolean;
  onSelectSection: (section: NavSectionId) => void;
  onToggleSidebar: () => void;
  onRefreshHealth: () => void;
  onOpenOnboarding: () => void;
  children: ReactNode;
}

export function AppShell({
  activeSection,
  sidebarCollapsed,
  reducedMotion,
  backendHealth,
  sidecarStatus = null,
  aiStatus = null,
  isCheckingBackend,
  onSelectSection,
  onToggleSidebar,
  onRefreshHealth,
  onOpenOnboarding,
  children,
}: AppShellProps): ReactElement {
  return (
    <MotionConfig reducedMotion={reducedMotion ? 'always' : 'user'}>
      <div
        className="flex h-screen w-screen overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]"
        data-reduced-motion={reducedMotion ? 'true' : 'false'}
      >
        <Sidebar
          activeSection={activeSection}
          collapsed={sidebarCollapsed}
          onSelectSection={onSelectSection}
          onToggleCollapse={onToggleSidebar}
        />

        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar
            activeSection={activeSection}
            backendHealth={backendHealth}
            sidecarStatus={sidecarStatus}
            aiStatus={aiStatus}
            isCheckingBackend={isCheckingBackend}
            onRefreshHealth={onRefreshHealth}
            onOpenOnboarding={onOpenOnboarding}
          />
          <main className="min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">{children}</main>
        </div>
      </div>
    </MotionConfig>
  );
}
