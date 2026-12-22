// Elements the editor moves focus to after a change: fields by their `at` (a check's "Show", a
// server refusal, a reordered app) and a few controls by a key (page tabs, page move buttons,
// boxes on the face). Each registers through a ref callback; nothing is looked up in the DOM.
import { useCallback, useMemo, useRef } from 'react';

export interface FocusOptions {
  /** Scroll the element into view first (fields a refusal points at). */
  scroll?: boolean;
  /** Select an input's text. */
  select?: boolean;
}

export function useFocusTargets() {
  const targets = useRef(new Map<string, HTMLElement[]>());

  /** A ref callback registering the element under `key` (several may share a key). */
  const register = useCallback(
    (key: string) => (element: HTMLElement | null) => {
      if (!element) return;
      const list = targets.current.get(key) ?? [];
      if (!list.includes(element)) targets.current.set(key, [...list, element]);
      return () => {
        const rest = (targets.current.get(key) ?? []).filter((el) => el !== element);
        if (rest.length) targets.current.set(key, rest);
        else targets.current.delete(key);
      };
    },
    [],
  );

  /** Focus the first element registered under `key`; false when there is none. */
  const focus = useCallback((key: string, options: FocusOptions = {}): boolean => {
    const element = targets.current.get(key)?.find((el) => el.isConnected);
    if (!element) return false;
    if (options.scroll) element.scrollIntoView({ block: 'nearest' });
    element.focus();
    if (options.select && element instanceof HTMLInputElement) element.select();
    return true;
  }, []);

  return useMemo(() => ({ register, focus }), [register, focus]);
}
