import { useEffect } from 'react';

interface ShortcutHandlers {
  onToggleSidebar: () => void;
  onGoHome: () => void;
  onGoAssistant: () => void;
  onGoSettings: () => void;
}

export function useKeyboardShortcuts(handlers: ShortcutHandlers): void {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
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
