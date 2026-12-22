import { useEffect } from 'react';
import { useLatest } from './useLatest';
import { useView } from './useView';

/**
 * Run `callback` each time this view is shown while signed in: on nav click, hash change,
 * session restore and every sign-in. This is the old module mount() hook; it is the only
 * trigger for reads (no polling). `wasHidden` is false when an already visible view is re-shown.
 */
export function useOnShow(callback: (event: { wasHidden: boolean }) => void): void {
  const { id, visible, onShow } = useView();
  const latest = useLatest(callback);
  const isVisible = useLatest(visible);
  useEffect(
    () =>
      onShow((event) => {
        if (event.view === id && isVisible.current) latest.current({ wasHidden: event.wasHidden });
      }),
    [onShow, id, isVisible, latest],
  );
}
