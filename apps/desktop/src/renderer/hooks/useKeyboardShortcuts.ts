import { useEffect } from 'react';

interface ShortcutHandlers {
  onToggleSidebar: () => void;
  onGoHome: () => void;
  onGoAssistant: () => void;
  onGoSettings: () => void;
  onTogglePushToTalk?: () => void;
  onEscapeCancelVoice?: () => void;
}

export function useKeyboardShortcuts(handlers: ShortcutHandlers): void {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape' && !event.ctrlKey && !event.shiftKey && !event.altKey) {
        handlers.onEscapeCancelVoice?.();
        return;
      }

      if (event.ctrlKey && event.shiftKey && !event.altKey && event.key.toLowerCase() === 'm') {
        event.preventDefault();
        handlers.onTogglePushToTalk?.();
        return;
      }

      if (!event.ctrlKey || event.shiftKey || event.altKey) {
        return;
      }
      const key = event.key.toLowerCase();
      if (key === 'b') {
        event.preventDefault();
        handlers.onToggleSidebar();
      } else if (key === '1') {
        event.preventDefault();
        handlers.onGoHome();
      } else if (key === '2') {
        event.preventDefault();
        handlers.onGoAssistant();
      } else if (key === ',') {
        event.preventDefault();
        handlers.onGoSettings();
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [handlers]);
}
