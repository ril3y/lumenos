import { useCallback, useRef } from 'react';

/** A stable subscribe/emit pair: a tiny event emitter owned by one component. */
export function useListeners<Event = void>() {
  const listeners = useRef(new Set<(event: Event) => void>());
  const subscribe = useCallback((listener: (event: Event) => void) => {
    listeners.current.add(listener);
    return () => {
      listeners.current.delete(listener);
    };
  }, []);
  const emit = useCallback((event: Event) => {
    for (const listener of [...listeners.current]) listener(event);
  }, []);
  return [subscribe, emit] as const;
}
