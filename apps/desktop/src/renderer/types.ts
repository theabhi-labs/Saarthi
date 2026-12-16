import type { SaarthiDesktopApi } from '@shared/contracts';

declare global {
  interface Window {
    saarthiDesktop?: SaarthiDesktopApi;
  }
}

export {};
