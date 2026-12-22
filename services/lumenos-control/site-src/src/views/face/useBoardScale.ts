// The artboard's scale (screen px per canvas px): it fits its column, and the window height on
// a desktop, and follows both as they change.
import { useEffect, useState, type RefObject } from 'react';

const INITIAL_SCALE = 0.33;

function fit(wrap: HTMLElement): number {
  const phone = matchMedia('(max-width: 760px)').matches;
  const height = phone ? innerHeight * 0.7 : Math.max(420, innerHeight - 120);
  return Math.max(0.12, Math.min(wrap.clientWidth / 1080, height / 1920));
}

export function useBoardScale(wrap: RefObject<HTMLElement | null>): number {
  const [scale, setScale] = useState(INITIAL_SCALE);
  useEffect(() => {
    const element = wrap.current;
    if (!element) return;
    const update = () => setScale(fit(element));
    // The observer also reports the first size, before the first paint.
    const observer = new ResizeObserver(update);
    observer.observe(element);
    window.addEventListener('resize', update);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', update);
    };
  }, [wrap]);
  return scale;
}
