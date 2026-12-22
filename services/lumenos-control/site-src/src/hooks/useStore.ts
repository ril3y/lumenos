import { useCallback, useRef, useState } from 'react';

/**
 * useReducer whose latest state can also be read synchronously with `get()`, for event handlers
 * and async flows that act on the outcome of an earlier dispatch (e.g. after an await). The
 * reducer stays pure; `get()` is never called during render.
 */
export function useStore<State, Action>(
  reducer: (state: State, action: Action) => State,
  initial: () => State,
) {
  const [state, setState] = useState(initial);
  const latest = useRef(state);
  const dispatch = useCallback(
    (action: Action) => {
      latest.current = reducer(latest.current, action);
      setState(latest.current);
    },
    [reducer],
  );
  const get = useCallback(() => latest.current, []);
  return [state, dispatch, get] as const;
}
