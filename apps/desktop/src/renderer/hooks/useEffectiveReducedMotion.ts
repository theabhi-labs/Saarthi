import { useEffect, useState } from 'react';
import type { ReducedMotionMode } from '@shared/contracts';

export function useEffectiveReducedMotion(mode: ReducedMotionMode): boolean {
  const [osPrefersReduced, setOsPrefersReduced] = useState<boolean>(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return false;
    }
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }
    const mediaQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    const handleChange = (event: MediaQueryListEvent): void => {
      setOsPrefersReduced(event.matches);
    };
    setOsPrefersReduced(mediaQuery.matches);
    mediaQuery.addEventListener('change', handleChange);
    return () => {
      mediaQuery.removeEventListener('change', handleChange);
    };
  }, []);

  if (mode === 'always') {
    return true;
  }
  if (mode === 'off') {
    return false;
  }
  return osPrefersReduced;
}
