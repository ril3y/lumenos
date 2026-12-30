// The simulator's state and setters. Changing awake, presence or the agent overlay fades the
// boxes whose visibility changes (sleep 700 ms, yield 300 ms, presence at the box's own times);
// any other change, and every edit of the page, draws the artboard afresh with no fades.
import { useMemo } from 'react';
import { useStore } from '../../../../hooks/useStore';
import { pageDoc } from '../commands/outcome';
import type { EditorActions } from '../editorTypes';
import type { Scenario } from '../model';
import type { Overlay, Presence } from '../types';
import {
  fadesFor,
  initialSimulator,
  type FadeReason,
  type SimSettings,
  type SimulatorState,
} from './simulator';

/** Where the simulator reads the page it fades (the editor's draft, or the Mirror's saved face). */
export type SimulatorTarget = Pick<EditorActions, 'target'>;

export interface SimulatorValue extends SimulatorState {
  /** Start at the owner's text size the first time the editor is shown. */
  boot: (textScale: number) => void;
  setScale: (scale: number) => void;
  setScenario: (scenario: Scenario) => void;
  /** Awake and presence together, as one change (fades as sleep when awake changes). */
  setSituation: (awake: boolean, presence: Presence) => void;
  setOverlay: (overlay: Overlay) => void;
  togglePlay: () => void;
  /** The fade of box `id` on `page` as drawn now. */
  fadeOf: (id: string, page: unknown) => string;
}

type SimulatorAction =
  | { type: 'boot'; scale: number }
  | { type: 'redraw'; settings: Partial<SimSettings>; restartCycles: boolean }
  | { type: 'fade'; settings: Partial<SimSettings>; fades: SimulatorState['fades'] };

function simulatorReducer(state: SimulatorState, action: SimulatorAction): SimulatorState {
  switch (action.type) {
    case 'boot':
      return state.booted ? state : { ...state, booted: true, scale: action.scale };
    case 'redraw':
      return {
        ...state,
        ...action.settings,
        fades: { page: null, byId: {} },
        cycleEpoch: state.cycleEpoch + (action.restartCycles ? 1 : 0),
      };
    case 'fade':
      return { ...state, ...action.settings, fades: action.fades };
  }
}

export function useSimulatorState(actions: SimulatorTarget): SimulatorValue {
  const [state, dispatch, get] = useStore(simulatorReducer, initialSimulator);

  const setters = useMemo(() => {
    /** Change a setting that shows or hides boxes, fading the ones that change. */
    const fade = (settings: Partial<SimSettings>, reason: FadeReason) => {
      const before = get();
      const { doc, page, catalog } = actions.target();
      const current = doc.pages[page];
      if (!current) return;
      const changed = fadesFor(
        pageDoc(doc, page),
        catalog,
        before,
        { ...before, ...settings },
        reason,
      );
      const kept = before.fades.page === current ? before.fades.byId : {};
      dispatch({
        type: 'fade',
        settings,
        fades: { page: current, byId: { ...kept, ...changed } },
      });
    };
    return {
      boot: (textScale: number) => dispatch({ type: 'boot', scale: textScale || 1 }),
      setScale: (scale: number) =>
        dispatch({ type: 'redraw', settings: { scale }, restartCycles: false }),
      setScenario: (scenario: Scenario) =>
        dispatch({ type: 'redraw', settings: { scenario }, restartCycles: true }),
      togglePlay: () =>
        dispatch({ type: 'redraw', settings: { play: !get().play }, restartCycles: true }),
      setSituation: (awake: boolean, presence: Presence) => {
        const before = get();
        if (before.awake === awake && before.presence === presence) return;
        fade({ awake, presence }, before.awake !== awake ? 'sleep' : 'presence');
      },
      setOverlay: (overlay: Overlay) => fade({ overlay }, 'yield'),
    };
  }, [actions, dispatch, get]);

  return useMemo(
    () => ({
      ...state,
      ...setters,
      fadeOf: (id: string, page: unknown) =>
        state.fades.page === page ? (state.fades.byId[id] ?? '0ms') : '0ms',
    }),
    [state, setters],
  );
}
