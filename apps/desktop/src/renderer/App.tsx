import { useCallback, useEffect, type ReactElement } from 'react';
import { Brain, CheckSquare, FolderKanban, MessageSquare, Workflow } from 'lucide-react';
import { ModuleComingSoonView } from '@renderer/components/common/ModuleComingSoonView';
import { ChatWorkspace } from '@renderer/components/chat/ChatWorkspace';
import { HomeDashboard } from '@renderer/components/dashboard/HomeDashboard';
import { AppShell } from '@renderer/components/layout/AppShell';
import { StartupErrorBoundary } from '@renderer/components/layout/StartupErrorBoundary';
import { SettingsView } from '@renderer/components/settings/SettingsView';
import { OnboardingModal } from '@renderer/features/onboarding/OnboardingModal';
import { useEffectiveReducedMotion } from '@renderer/hooks/useEffectiveReducedMotion';
import { useKeyboardShortcuts } from '@renderer/hooks/useKeyboardShortcuts';
import { desktopBridge } from '@renderer/services/desktopBridge';
import { useAppStore } from '@renderer/stores/useAppStore';
import { useChatStore } from '@renderer/stores/useChatStore';
import { useVoiceStore } from '@renderer/stores/useVoiceStore';
import { isVoiceBusyState } from '@renderer/voice/voiceStateMachine';

export function App(): ReactElement {
  const activeSection = useAppStore((s) => s.activeSection);
  const activeSettingsTab = useAppStore((s) => s.activeSettingsTab);
  const preferences = useAppStore((s) => s.preferences);
  const appInfo = useAppStore((s) => s.appInfo);
  const backendHealth = useAppStore((s) => s.backendHealth);
  const sidecarStatus = useAppStore((s) => s.sidecarStatus);
  const aiStatus = useAppStore((s) => s.aiStatus);
  const isCheckingBackend = useAppStore((s) => s.isCheckingBackend);
  const isRestartingSidecar = useAppStore((s) => s.isRestartingSidecar);
  const onboardingOpen = useAppStore((s) => s.onboardingOpen);
  const voiceVisualState = useAppStore((s) => s.voiceVisualState);
  const hydrate = useAppStore((s) => s.hydrate);
  const setActiveSection = useAppStore((s) => s.setActiveSection);
  const setActiveSettingsTab = useAppStore((s) => s.setActiveSettingsTab);
  const toggleSidebar = useAppStore((s) => s.toggleSidebar);
  const updatePreferences = useAppStore((s) => s.updatePreferences);
  const completeOnboarding = useAppStore((s) => s.completeOnboarding);
  const reopenOnboarding = useAppStore((s) => s.reopenOnboarding);
  const skipOnboardingForSession = useAppStore((s) => s.skipOnboardingForSession);
  const refreshBackendHealth = useAppStore((s) => s.refreshBackendHealth);
  const restartSidecar = useAppStore((s) => s.restartSidecar);
  const setVoiceVisualState = useAppStore((s) => s.setVoiceVisualState);

  const messages = useChatStore((s) => s.messages);
  const isThinking = useChatStore((s) => s.isThinking);
  const isStreaming = useChatStore((s) => s.isStreaming);
  const chatError = useChatStore((s) => s.error);
  const getServiceMode = useChatStore((s) => s.getServiceMode);
  const sendMessage = useChatStore((s) => s.sendMessage);
  const cancelGeneration = useChatStore((s) => s.cancelGeneration);
  const retryLastPrompt = useChatStore((s) => s.retryLastPrompt);
  const clearConversation = useChatStore((s) => s.clearConversation);
  const dismissError = useChatStore((s) => s.dismissError);

  const voiceSessionState = useVoiceStore((s) => s.sessionState);
  const voiceMicLevel = useVoiceStore((s) => s.micLevel);
  const pendingTranscript = useVoiceStore((s) => s.pendingTranscript);
  const transcriptLanguage = useVoiceStore((s) => s.transcriptLanguage);
  const voiceCatalog = useVoiceStore((s) => s.voiceCatalog);
  const isLoadingVoices = useVoiceStore((s) => s.isLoadingVoices);
  const micPermissionStatus = useVoiceStore((s) => s.micPermissionStatus);
  const voiceError = useVoiceStore((s) => s.voiceError);
  const ttsNotice = useVoiceStore((s) => s.ttsNotice);
  const initializeVoiceIntegration = useVoiceStore((s) => s.initializeVoiceIntegration);
  const refreshVoices = useVoiceStore((s) => s.refreshVoices);
  const startPushToTalk = useVoiceStore((s) => s.startPushToTalk);
  const stopPushToTalk = useVoiceStore((s) => s.stopPushToTalk);
  const confirmTranscript = useVoiceStore((s) => s.confirmTranscript);
  const discardTranscript = useVoiceStore((s) => s.discardTranscript);
  const cancelVoice = useVoiceStore((s) => s.cancelVoice);
  const testVoicePlayback = useVoiceStore((s) => s.testVoicePlayback);
  const dismissVoiceError = useVoiceStore((s) => s.dismissVoiceError);

  const voiceLiveMode = desktopBridge.isElectronAvailable();

  const effectiveReducedMotion = useEffectiveReducedMotion(preferences.reducedMotionMode);

  useEffect(() => {
    void hydrate();
    initializeVoiceIntegration();
  }, [hydrate, initializeVoiceIntegration]);

  useEffect(() => {
    if (sidecarStatus?.state === 'ready' && desktopBridge.isElectronAvailable()) {
      void refreshVoices();
    }
  }, [sidecarStatus?.state, refreshVoices]);

  useEffect(() => {
    const onBeforeUnload = (): void => {
      if (isVoiceBusyState(useVoiceStore.getState().sessionState)) {
        void useVoiceStore.getState().cancelVoice();
      }
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => {
      window.removeEventListener('beforeunload', onBeforeUnload);
    };
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', preferences.theme);
  }, [preferences.theme]);

  const handleToggleSidebar = useCallback(() => {
    void toggleSidebar();
  }, [toggleSidebar]);

  const handleGoHome = useCallback(() => {
    setActiveSection('home');
  }, [setActiveSection]);

  const handleGoAssistant = useCallback(() => {
    setActiveSection('assistant');
  }, [setActiveSection]);

  const handleGoSettings = useCallback(() => {
    setActiveSection('settings');
  }, [setActiveSection]);

  const handleTogglePushToTalk = useCallback(() => {
    if (!desktopBridge.isElectronAvailable()) {
      return;
    }
    setActiveSection('assistant');
    if (useVoiceStore.getState().sessionState === 'LISTENING') {
      void stopPushToTalk();
    } else {
      void startPushToTalk();
    }
  }, [setActiveSection, startPushToTalk, stopPushToTalk]);

  const handleEscapeCancelVoice = useCallback(() => {
    const current = useVoiceStore.getState().sessionState;
    if (isVoiceBusyState(current) || current === 'AWAITING_CONFIRMATION') {
      void cancelVoice();
    }
  }, [cancelVoice]);

  useKeyboardShortcuts({
    onToggleSidebar: handleToggleSidebar,
    onGoHome: handleGoHome,
    onGoAssistant: handleGoAssistant,
    onGoSettings: handleGoSettings,
    onTogglePushToTalk: handleTogglePushToTalk,
    onEscapeCancelVoice: handleEscapeCancelVoice,
  });

  const handleQuickPrompt = (prompt: string): void => {
    setActiveSection('assistant');
    void sendMessage(prompt);
  };

  return (
    <StartupErrorBoundary>
      <AppShell
        activeSection={activeSection}
        sidebarCollapsed={preferences.sidebarCollapsed}
        reducedMotion={effectiveReducedMotion}
        backendHealth={backendHealth}
        sidecarStatus={sidecarStatus}
        aiStatus={aiStatus}
        isCheckingBackend={isCheckingBackend}
        onSelectSection={setActiveSection}
        onToggleSidebar={() => {
          void toggleSidebar();
        }}
        onRefreshHealth={() => {
          void refreshBackendHealth();
        }}
        onOpenOnboarding={reopenOnboarding}
      >
        {activeSection === 'home' ? (
          <HomeDashboard
            appInfo={appInfo}
            backendHealth={backendHealth}
            sidecarStatus={sidecarStatus}
            aiStatus={aiStatus}
            onQuickPrompt={handleQuickPrompt}
            onNavigate={setActiveSection}
          />
        ) : null}

        {activeSection === 'assistant' ? (
          <ChatWorkspace
            messages={messages}
            isThinking={isThinking}
            isStreaming={isStreaming}
            serviceMode={getServiceMode()}
            aiStatus={aiStatus}
            sidecarStatus={sidecarStatus}
            error={chatError}
            voiceVisualState={voiceVisualState}
            reducedMotion={effectiveReducedMotion}
            onSendMessage={(prompt) => {
              void sendMessage(prompt);
            }}
            onCancelGeneration={cancelGeneration}
            onRetry={() => {
              void retryLastPrompt();
            }}
            onDismissError={dismissError}
            onClearConversation={clearConversation}
            onSelectVoiceState={setVoiceVisualState}
            voiceLiveMode={voiceLiveMode}
            voiceSessionState={voiceSessionState}
            voiceMicLevel={voiceMicLevel}
            voiceInputEnabled={preferences.voiceInputEnabled}
            voiceOutputEnabled={preferences.voiceOutputEnabled}
            voiceLanguage={preferences.voiceLanguage}
            pendingTranscript={pendingTranscript}
            transcriptLanguage={transcriptLanguage}
            voiceError={voiceError}
            ttsNotice={ttsNotice}
            onStartPtt={() => {
              void startPushToTalk();
            }}
            onStopPtt={() => {
              void stopPushToTalk();
            }}
            onConfirmTranscript={(editedText) => {
              void confirmTranscript(editedText);
            }}
            onDiscardTranscript={discardTranscript}
            onRetakeVoice={() => {
              discardTranscript();
              void startPushToTalk();
            }}
            onCancelVoice={() => {
              void cancelVoice();
            }}
            onDismissVoiceError={dismissVoiceError}
            onToggleVoiceOutput={() => {
              void updatePreferences({ voiceOutputEnabled: !preferences.voiceOutputEnabled });
            }}
          />
        ) : null}

        {activeSection === 'conversations' ? (
          <ModuleComingSoonView
            title="Conversations Archive"
            subtitle="Searchable, locally stored Hindi, Hinglish, and English conversation threads."
            targetPhase="Phase 4–5"
            icon={<MessageSquare className="h-6 w-6" aria-hidden={true} />}
            plannedCapabilities={[
              'Local SQLite WAL conversation storage',
              'Thread rename, archive & delete',
              'Source citations for files & web pages',
              'In-memory Incognito sessions (v1.0)',
            ]}
            securityNote="Conversations stay on your Windows drive by default, with explicit cloud-transfer disclosure before enabling any live AI provider."
            onOpenAssistant={handleGoAssistant}
          />
        ) : null}

        {activeSection === 'tasks' ? (
          <ModuleComingSoonView
            title="Tasks & Approval Center"
            subtitle="Inspectable multi-step plans with Risk Tier 0–3 execution gates."
            targetPhase="Phase 6"
            icon={<CheckSquare className="h-6 w-6" aria-hidden={true} />}
            plannedCapabilities={[
              'Step-by-step plan & status tracking',
              'Exact single-use approval cards (Tier 2/3)',
              'Global Kill Switch (Esc / Stop)',
              'Human Handoff for logins & CAPTCHAs',
            ]}
            securityNote="Every sensitive or destructive action will bind cryptographically to exact arguments (`args_sha256`) and require your explicit approval."
            onOpenAssistant={handleGoAssistant}
          />
        ) : null}

        {activeSection === 'files' ? (
          <ModuleComingSoonView
            title="Files & Documents"
            subtitle="Read, summarize, and organize files strictly inside user-granted folders."
            targetPhase="Phase 6"
            icon={<FolderKanban className="h-6 w-6" aria-hidden={true} />}
            plannedCapabilities={[
              'Explicit workspace folder grants',
              'PDF, TXT, MD & CSV text extraction',
              'Recycle Bin safe deletion only',
              'DOCX & XLSX workflows (v1.0)',
            ]}
            securityNote="Path traversal (`..`), symlink escapes, and access outside user-granted folders are blocked by the Python Policy Engine."
            onOpenAssistant={handleGoAssistant}
          />
        ) : null}

        {activeSection === 'automations' ? (
          <ModuleComingSoonView
            title="Desktop & Browser Automations"
            subtitle="Isolated Playwright web tasks and non-elevated Windows UI Automation."
            targetPhase="Phase 6–8"
            icon={<Workflow className="h-6 w-6" aria-hidden={true} />}
            plannedCapabilities={[
              'Isolated Saarthi Playwright browser profile',
              'Allowlisted desktop application launcher',
              'Windows UI Automation via pywinauto (v1.0)',
              'Append-only security audit log',
            ]}
            securityNote="Personal browser cookies are isolated by default, unrestricted shell execution is permanently disabled, and external submissions require Tier 3 confirmation."
            onOpenAssistant={handleGoAssistant}
          />
        ) : null}

        {activeSection === 'memory' ? (
          <ModuleComingSoonView
            title="Long-Term Memory Inspector"
            subtitle="Transparent local SQLite FTS5 memory store under your full control."
            targetPhase="Phase 5"
            icon={<Brain className="h-6 w-6" aria-hidden={true} />}
            plannedCapabilities={[
              'Search, edit, pin & delete memories',
              'Hinglish/Roman-Hindi query normalization',
              'Ask-Before-Saving default capture mode',
              'JSON / Markdown export & full wipe',
            ]}
            securityNote="Memories stay local in SQLite (`jarvis.db` / Saarthi store), never store plaintext API keys, and support immediate 1-click deletion."
            onOpenAssistant={handleGoAssistant}
          />
        ) : null}

        {activeSection === 'settings' ? (
          <SettingsView
            activeTab={activeSettingsTab}
            preferences={preferences}
            appInfo={appInfo}
            aiStatus={aiStatus}
            sidecarStatus={sidecarStatus}
            isRestartingSidecar={isRestartingSidecar}
            voiceCatalog={voiceCatalog}
            isLoadingVoices={isLoadingVoices}
            micPermissionStatus={micPermissionStatus}
            voiceSessionState={voiceSessionState}
            ttsNotice={ttsNotice}
            voiceError={voiceError}
            onSelectTab={setActiveSettingsTab}
            onUpdatePreferences={(patch) => {
              void updatePreferences(patch);
            }}
            onReplayOnboarding={reopenOnboarding}
            onRestartSidecar={() => {
              void restartSidecar();
            }}
            onRefreshVoices={() => {
              void refreshVoices();
            }}
            onTestVoice={() => {
              void testVoicePlayback();
            }}
          />
        ) : null}
      </AppShell>

      <OnboardingModal
        open={onboardingOpen}
        preferences={preferences}
        onUpdatePreferences={(patch) => {
          void updatePreferences(patch);
        }}
        onComplete={() => {
          void completeOnboarding();
        }}
        onSkip={skipOnboardingForSession}
      />
    </StartupErrorBoundary>
  );
}
