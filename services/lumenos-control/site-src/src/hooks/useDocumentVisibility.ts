import { useEffect } from 'react';
import { useLatest } from './useLatest';

/** Call `callback(visible)` on every document visibilitychange. */
export function useDocumentVisibility(callback: (visible: boolean) => void): void {
  const latest = useLatest(callback);
  useEffect(() => {
    const onChange = () => latest.current(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', onChange);
    return () => document.removeEventListener('visibilitychange', onChange);
  }, [latest]);
}
