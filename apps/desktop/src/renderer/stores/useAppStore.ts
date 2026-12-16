import { create } from 'zustand';
import {
  DEFAULT_UI_PREFERENCES,
  type AiProviderStatusPayload,
  type AppRuntimeInfo,
  type BackendHealthStatus,
  type SidecarStatusPayload,
  type UiPreferences,
} from '@shared/contracts';
import { desktopBridge } from '@renderer/services/desktopBridge';
import type { NavSectionId, SettingsTabId, VoiceVisualState } from '@renderer/types/ui';

let sidecarUnsubscribe: (() => void) | null = null;

interface AppState {
  initialized: boolean;
  isHydrating: boolean;
  activeSection: NavSectionId;
  activeSettingsTab: SettingsTabId;
  preferences: UiPreferences;
  appInfo: AppRuntimeInfo | null;
  backendHealth: BackendHealthStatus | null;
  sidecarStatus: SidecarStatusPayload | null;
  aiStatus: AiProviderStatusPayload | null;
  isCheckingBackend: boolean;
  isRestartingSidecar: boolean;
  onboardingOpen: boolean;
  voiceVisualState: VoiceVisualState;
  hydrate: () => Promise<void>;
  setActiveSection: (section: NavSectionId) => void;
  setActiveSettingsTab: (tab: SettingsTabId) => void;
  toggleSidebar: () => Promise<void>;
  updatePreferences: (patch: Partial<UiPreferences>) => Promise<void>;
  completeOnboarding: () => Promise<void>;
  reopenOnboarding: () => void;
  skipOnboardingForSession: () => void;
  refreshBackendHealth: () => Promise<void>;
  restartSidecar: () => Promise<void>;
  setVoiceVisualState: (state: VoiceVisualState) => void;
}

export const useAppStore = create<AppState>((set, get) => ({
  initialized: false,
  isHydrating: false,
  activeSection: 'home',
  activeSettingsTab: 'general',
  preferences: { ...DEFAULT_UI_PREFERENCES },
  appInfo: null,
  backendHealth: null,
  sidecarStatus: null,
  aiStatus: null,
  isCheckingBackend: false,
  isRestartingSidecar: false,
  onboardingOpen: false,
  voiceVisualState: 'idle',

  hydrate: async () => {
    if (get().initialized || get().isHydrating) {
      return;
    }
    set({ isHydrating: true });

    if (!sidecarUnsubscribe && desktopBridge.isElectronAvailable()) {
      sidecarUnsubscribe = desktopBridge.onSidecarStatus((nextStatus) => {
        set({ sidecarStatus: nextStatus });
        if (nextStatus.state === 'ready' || nextStatus.state === 'failed') {
          void get().refreshBackendHealth();
        }
      });
    }

    try {
      const [info, prefs, health, sidecar, ai] = await Promise.all([
        desktopBridge.getAppInfo(),
        desktopBridge.getPreferences(),
        desktopBridge.checkBackendHealth(),
        desktopBridge.getSidecarStatus(),
        desktopBridge.getAiStatus(),
      ]);
      set({
        appInfo: info,
        preferences: prefs,
        backendHealth: health,
        sidecarStatus: sidecar,
        aiStatus: ai,
        onboardingOpen: !prefs.onboardingCompleted,
        initialized: true,
        isHydrating: false,
      });
    } catch {
      set({
        initialized: true,
        isHydrating: false,
        onboardingOpen: !get().preferences.onboardingCompleted,
      });
    }
  },

  setActiveSection: (section) => {
    set({ activeSection: section });
  },

  setActiveSettingsTab: (tab) => {
    set({ activeSettingsTab: tab });
  },

  toggleSidebar: async () => {
    const nextCollapsed = !get().preferences.sidebarCollapsed;
    await get().updatePreferences({ sidebarCollapsed: nextCollapsed });
  },

  updatePreferences: async (patch) => {
    const optimistic = { ...get().preferences, ...patch };
    set({ preferences: optimistic });
    const persisted = await desktopBridge.updatePreferences(patch);
    set({ preferences: persisted });
  },

  completeOnboarding: async () => {
    const updated = await desktopBridge.completeOnboarding();
    set({ preferences: updated, onboardingOpen: false });
  },

  reopenOnboarding: () => {
    set({ onboardingOpen: true });
  },

  skipOnboardingForSession: () => {
    set({ onboardingOpen: false });
  },

  refreshBackendHealth: async () => {
    set({ isCheckingBackend: true });
    try {
      const [health, sidecar, ai] = await Promise.all([
        desktopBridge.checkBackendHealth(),
        desktopBridge.getSidecarStatus(),
        desktopBridge.getAiStatus(),
      ]);
      set({
        backendHealth: health,
        sidecarStatus: sidecar,
        aiStatus: ai,
        isCheckingBackend: false,
      });
    } catch {
      set({
        isCheckingBackend: false,
        backendHealth: {
          reachable: false,
          status: 'error',
          checkedAt: new Date().toISOString(),
          message: 'Unable to query local backend status.',
        },
      });
    }
  },

  restartSidecar: async () => {
    set({ isRestartingSidecar: true });
    try {
      const sidecar = await desktopBridge.restartSidecar();
      set({ sidecarStatus: sidecar, isRestartingSidecar: false });
      await get().refreshBackendHealth();
    } catch {
      set({ isRestartingSidecar: false });
    }
  },

  setVoiceVisualState: (state) => {
    set({ voiceVisualState: state });
  },
}));
