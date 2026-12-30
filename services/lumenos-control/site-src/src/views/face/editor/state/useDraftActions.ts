// Actions on the draft and on where the owner is. Changes that move focus are drawn first
// (flushSync) so the element to focus exists, as React's docs recommend for focus and scroll.
import { useEffect, useMemo, useRef } from 'react';
import { flushSync } from 'react-dom';
import { hashForView } from '../../../../shell/routes';
import { checkRows } from '../checks';
import { boxPath, type EditTarget, type Outcome } from '../commands/outcome';
import { pageTabAt } from '../commands/pages';
import { boxPlace } from '../describe';
import type { EditOptions } from '../editorTypes';
import { pathOf, ruleView } from '../messages';
import type { Catalog, Container, FaceDoc } from '../model';
import type { EditorView, SideTab } from '../types';
import type { FocusOptions } from '../useFocusTargets';
import { cloneDoc } from './docKeys';
import type { DraftAction, DraftState } from './draft';

/** How long a two-step button stays armed. */
const ARMED_MS = 5000;

export interface DraftDeps {
  dispatch: (action: DraftAction) => void;
  get: () => DraftState;
  catalog: () => Catalog;
  focus: (key: string, options?: FocusOptions) => boolean;
  status: (text: string, tone?: 'info' | 'error') => void;
}

export function useDraftActions({ dispatch, get, catalog, focus, status }: DraftDeps) {
  const armedTimer = useRef<number | undefined>(undefined);
  /** A field to focus once another view shows it (a "Show" that switched views). */
  const focusOnShow = useRef<string | null>(null);

  useEffect(() => () => window.clearTimeout(armedTimer.current), []);

  return useMemo(() => {
    const target = (): EditTarget => {
      const { doc, page, selected } = get();
      if (!doc) throw new Error('The face has not loaded yet');
      return { doc, page, selected, catalog: catalog() };
    };

    /** Focus the field at `at`, else the X field of the box it is about (the old mark()). */
    const focusField = (at: string) => {
      if (focus(at, { scroll: true }) || !pathOf(at)) return;
      const { page, selected } = get();
      focus(boxPath(page, selected, '.x'), { scroll: true });
    };

    /** Dispatch `action`; with a focus key, draw it first and then focus. */
    const dispatchAndFocus = (action: DraftAction, key?: string) => {
      if (!key) return dispatch(action);
      flushSync(() => dispatch(action));
      focusField(key);
    };

    const apply = (outcome: Outcome) => {
      if (!outcome) return;
      if (!outcome.ok) return status(outcome.reason, 'error');
      if (outcome.status) status(outcome.status);
      const { doc, announce, place, focus: key } = outcome;
      dispatchAndFocus({ type: 'commit', doc, announce, place }, key);
    };

    const edit = (
      what: string | undefined,
      change: (doc: FaceDoc) => void,
      options: Pick<EditOptions, 'focus'> = {},
    ) => {
      const next = cloneDoc(target().doc);
      change(next);
      apply({ ok: true, doc: next, announce: what, focus: options.focus });
    };

    const editBox = (
      index: number,
      change: (box: Container) => void,
      options: EditOptions = {},
    ) => {
      const { doc, page } = target();
      const next = cloneDoc(doc);
      const box = next.pages[page]!.containers[index];
      if (!box) return;
      change(box);
      apply({
        ok: true,
        doc: next,
        announce: options.announce ?? boxPlace(box),
        focus: options.focus,
      });
    };

    const reveal = (at: string | null | undefined) => {
      const where = at || '';
      const view: EditorView = /^rules/.test(where) ? ruleView(where) : 'face';
      if (get().view !== view) {
        dispatch({ type: 'reveal', at: where });
        focusOnShow.current = where;
        location.hash = hashForView(view);
        return;
      }
      dispatchAndFocus({ type: 'reveal', at: where }, where);
    };

    const show = (view: EditorView) => {
      const pending = focusOnShow.current;
      focusOnShow.current = null;
      dispatchAndFocus({ type: 'show', view }, pending ?? undefined);
    };

    const arm = (key: string | null) => {
      window.clearTimeout(armedTimer.current);
      dispatch({ type: 'arm', key });
      if (key)
        armedTimer.current = window.setTimeout(
          () => dispatch({ type: 'arm', key: null }),
          ARMED_MS,
        );
    };

    return {
      target,
      apply,
      edit,
      editBox,
      reveal,
      show,
      arm,
      drag: (doc: FaceDoc) => dispatch({ type: 'drag', doc }),
      endDrag: (what: string) => {
        const { doc } = get();
        if (doc) dispatch({ type: 'commit', doc, announce: what });
      },
      undo: () => dispatch({ type: 'undo' }),
      redo: () => dispatch({ type: 'redo' }),
      select: (index: number) => dispatch({ type: 'select', index }),
      /** Select box `index`, show its Box tab and focus its X field (Enter on a box). */
      inspectBox: (index: number) => {
        flushSync(() => {
          dispatch({ type: 'place', place: { tab: 'inspect' } });
          dispatch({ type: 'select', index });
        });
        focusField(boxPath(get().page, index, '.x'));
      },
      setTab: (tab: SideTab) => dispatch({ type: 'place', place: { tab } }),
      setPage: (page: number) => {
        const { doc, page: current } = get();
        if (page === current || !doc?.pages[page]) return;
        dispatchAndFocus({ type: 'page', page }, pageTabAt(page));
      },
      setAddMenu: (open: boolean) => dispatch({ type: 'place', place: { addMenuOpen: open } }),
      showChecks: () => {
        const { doc, page } = target();
        dispatch({ type: 'check', rows: checkRows(doc.pages[page]!.containers, catalog()) });
      },
      closeChecks: () => dispatch({ type: 'check', rows: null }),
    };
  }, [dispatch, get, catalog, focus, status]);
}
