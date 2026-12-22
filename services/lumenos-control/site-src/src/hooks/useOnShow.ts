import { useEffect } from 'react';
import { useLatest } from './useLatest';
import { useView } from './useView';

/**
 * Run `callback` each time this view is shown while signed in: on nav click, hash change,
 * session restore and every sign-in. This is the old module mount() hook; it is the only
 * trigger for reads (no polling). `wasHidden` is false when an already visible view is re-shown.
 */
export function useOnShow(callback: (event: { wasHidden: boolean }) => void): void {
  const { shown, visible, id } = useView();
  const latest = useLatest(callback);
  const seq = shown?.seq ?? 0;
  useEffect(() => {
    if (!shown || shown.view !== id || !visible) return;
    latest.current({ wasHidden: shown.wasHidden });
    // Only a new show event fires; `visible` is read at that moment.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seq]);
}
