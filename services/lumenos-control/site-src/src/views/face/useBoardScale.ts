// The artboard's scale (screen px per canvas px): in the editor it fits its column, and the window
// height on a desktop; in 'box' mode it fits the wrapper's own width and height (the wrapper's
// size is set by its layout, never by the board). It follows both as they change.
import { useEffect, useState, type RefObject } from 'react';

const INITIAL_SCALE = 0.33;

export type BoardFit = 'window' | 'box';

function fit(wrap: HTMLElement, mode: BoardFit): number {
  if (mode === 'box') {
    return Math.max(0.05, Math.min(wrap.clientWidth / 1080, wrap.clientHeight / 1920));
  }
  const phone = matchMedia('(max-width: 760px)').matches;
  const height = phone ? innerHeight * 0.7 : Math.max(420, innerHeight - 120);
  return Math.max(0.12, Math.min(wrap.clientWidth / 1080, height / 1920));
}

export function useBoardScale(
  wrap: RefObject<HTMLElement | null>,
  mode: BoardFit = 'window',
): number {
  const [scale, setScale] = useState(INITIAL_SCALE);
  useEffect(() => {
    const element = wrap.current;
    if (!element) return;
    const update = () => setScale(fit(element, mode));
    // The observer also reports the first size, before the first paint.
    const observer = new ResizeObserver(update);
    observer.observe(element);
    window.addEventListener('resize', update);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', update);
    };
  }, [wrap, mode]);
  return scale;
}
