// Call `poll` every `ms` while `active`, this view is shown and the page is visible.
import { useEffect, useState } from 'react';
import { useDocumentVisibility } from '../../hooks/useDocumentVisibility';
import { useLatest } from '../../hooks/useLatest';
import { useView } from '../../hooks/useView';

export function usePollWhile(active: boolean, poll: () => Promise<unknown>, ms: number): void {
  const { visible } = useView();
  const [pageVisible, setPageVisible] = useState(() => document.visibilityState === 'visible');
  useDocumentVisibility(setPageVisible);
  const latest = useLatest(poll);
  const running = active && visible && pageVisible;

  useEffect(() => {
    if (!running) return;
    let alive = true;
    let timer = 0;
    const tick = async () => {
      await latest.current().catch(() => undefined);
      if (alive) timer = window.setTimeout(() => void tick(), ms);
    };
    timer = window.setTimeout(() => void tick(), ms);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [running, latest, ms]);
}
