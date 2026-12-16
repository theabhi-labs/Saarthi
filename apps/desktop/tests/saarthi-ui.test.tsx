import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { App } from '@renderer/App';
import { MockSaarthiChatService } from '@renderer/services/chatService';
import { useAppStore } from '@renderer/stores/useAppStore';
import { setChatServiceForTesting, useChatStore } from '@renderer/stores/useChatStore';
import { DEFAULT_UI_PREFERENCES } from '@shared/contracts';

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

function resetStores(onboardingCompleted = true): void {
  setChatServiceForTesting(new MockSaarthiChatService(5));
  useChatStore.setState({ messages: [], isThinking: false, error: null });
  useAppStore.setState({
    initialized: true,
    isHydrating: false,
    activeSection: 'home',
    activeSettingsTab: 'general',
    preferences: { ...DEFAULT_UI_PREFERENCES, onboardingCompleted },
    appInfo: {
      appName: 'Saarthi',
      appVersion: '0.1.0-phase3',
      platform: 'win32',
      totalRamGb: 8,
      systemReducedMotion: false,
    },
    backendHealth: {
      reachable: false,
      status: 'unreachable',
      checkedAt: '2026-12-16T10:45:00.000Z',
      message: 'Local backend sidecar is not running (standalone UI mode).',
    },
    isCheckingBackend: false,
    onboardingOpen: !onboardingCompleted,
    voiceVisualState: 'idle',
  });
}

describe('Phase 3 Saarthi Desktop UI Behavior', () => {
  beforeEach(() => {
    resetStores(true);
  });

  it('renders Saarthi shell, Home dashboard, and all 8 sidebar sections', () => {
    render(<App />);

    expect(screen.getByRole('heading', { name: /Welcome to Saarthi/i })).toBeTruthy();
    const nav = within(screen.getByLabelText('Saarthi sections'));
    const expectedNav = [
      'Home',
      'Assistant',
      'Conversations',
      'Tasks',
      'Files',
      'Automations',
      'Memory',
      'Settings',
    ];
    for (const label of expectedNav) {
      expect(nav.getByRole('button', { name: new RegExp(`^${label}`, 'i') })).toBeTruthy();
    }
  });

  it('collapses and expands the sidebar while keeping accessible labels', async () => {
    render(<App />);

    const aside = screen.getByLabelText('Primary Navigation');
    expect(aside.getAttribute('data-collapsed')).toBe('false');

    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }));
    await waitFor(() => {
      expect(aside.getAttribute('data-collapsed')).toBe('true');
    });

    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Assistant' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Expand sidebar' }));
    await waitFor(() => {
      expect(aside.getAttribute('data-collapsed')).toBe('false');
    });
  });

  it('shows honest Coming Soon states on Phase 4-8 placeholder sections', () => {
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: /Memory/i }));
    expect(screen.getByRole('heading', { name: /Long-Term Memory Inspector/i })).toBeTruthy();
    expect(screen.getByText(/Coming Soon \(Phase 5\)/i)).toBeTruthy();
  });

  it('handles chat Enter to send, Shift+Enter newline, thinking/empty/error states, and clear confirmation', async () => {
    setChatServiceForTesting(new MockSaarthiChatService(40));
    render(<App />);

    fireEvent.click(screen.getByRole('button', { name: /^Assistant$/i }));
    expect(screen.getByText(/Start a Phase 3 Preview Conversation/i)).toBeTruthy();

    const textarea = screen.getByLabelText('Message Saarthi');

    // Shift+Enter inserts newline and does NOT submit
    fireEvent.change(textarea, { target: { value: 'Line 1' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: true });
    expect(useChatStore.getState().messages).toHaveLength(0);

    // Enter sends message to isolated mock service
    fireEvent.change(textarea, { target: { value: 'Namaste Saarthi' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    expect(screen.getByText(/Saarthi mock service is thinking/i)).toBeTruthy();

    await waitFor(() => {
      expect(screen.getByText(/\[Simulated Phase 3 Preview\] Namaste!/i)).toBeTruthy();
    });

    // Trigger simulated error state
    fireEvent.change(textarea, { target: { value: '/simulate-error' } });
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeTruthy();
      expect(screen.getByText(/Simulated error triggered/i)).toBeTruthy();
    });

    // Clear conversation requires confirmation dialog
    fireEvent.click(screen.getByRole('button', { name: 'Clear conversation' }));
    expect(screen.getByRole('dialog')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Clear Conversation' }));

    expect(screen.getByText(/Start a Phase 3 Preview Conversation/i)).toBeTruthy();
  });

  it('cycles all 6 Voice UI visual states without real audio capture', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: /^Assistant$/i }));

    expect(screen.getByText(/No real microphone capture or TTS active/i)).toBeTruthy();

    const states = ['Listening', 'Processing', 'Speaking', 'Interrupted', 'Error', 'Idle'];
    for (const label of states) {
      fireEvent.click(screen.getByRole('button', { name: label }));
      expect(screen.getByRole('img', { name: new RegExp(label, 'i') })).toBeTruthy();
    }
  });

  it('navigates all 7 Settings sections, updates theme, and exposes no API key inputs', async () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: /^Settings$/i }));

    const tabs = [
      'General',
      'Appearance',
      'AI Providers',
      'Voice',
      'Privacy',
      'Permissions',
      'About Saarthi',
    ];
    for (const tab of tabs) {
      fireEvent.click(screen.getByRole('button', { name: new RegExp(tab, 'i') }));
      expect(screen.getByRole('heading', { name: new RegExp(tab, 'i') })).toBeTruthy();
    }

    fireEvent.click(screen.getByRole('button', { name: /^Appearance$/i }));
    fireEvent.click(screen.getByRole('radio', { name: /light Mode/i }));
    await waitFor(() => {
      expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    });

    // Ensure zero credential inputs exist in AI Providers placeholder
    fireEvent.click(screen.getByRole('button', { name: /AI Providers/i }));
    expect(screen.queryByPlaceholderText(/api key/i)).toBeNull();
  });

  it('supports completing the 5-step onboarding wizard', async () => {
    resetStores(false);
    render(<App />);

    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByText(/Step 1 of 5/i)).toBeTruthy();

    for (let i = 0; i < 4; i += 1) {
      fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    }

    expect(screen.getByText(/Step 5 of 5/i)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Finish Setup/i }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(useAppStore.getState().preferences.onboardingCompleted).toBe(true);
    });
  });

  it('keeps Renderer isolated from Node.js and Electron secrets', () => {
    render(<App />);
    expect((window as unknown as Record<string, unknown>)['require']).toBeUndefined();
    expect(window.saarthiDesktop).toBeUndefined(); // browser/vitest preview has no raw Node/token leakage
  });
});
