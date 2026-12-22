// The draft and where the owner is in the editor, as one pure reducer. One schema-2 draft is
// shared by the Face, Schedules and Motion views: one undo history for all three.
//
// Documents are never edited in place: every change is a new document (see cloneDoc), so the
// undo and redo stacks simply hold earlier documents.
import { boxPlace } from '../describe';
import { pageAt, pathOf } from '../messages';
import type { FaceDoc } from '../model';
import type { CheckRow, EditorView, SideTab } from '../types';

const UNDO_LIMIT = 100;

export interface Announcement {
  text: string;
  /** Bumps with every announcement so the same words are announced again. */
  seq: number;
}

/** Where the owner is: the page, the selected box and the side panel tab. */
export interface Place {
  page: number;
  /** Index of the selected box on the page, or -1. */
  selected: number;
  tab: SideTab;
  addMenuOpen: boolean;
}

export interface DraftState extends Place {
  /** The view the editor was last shown in (its root draws the save bar and the draft). */
  view: EditorView;
  /** What the editor shows; differs from `committed` only during a box drag. */
  doc: FaceDoc | null;
  /** The last committed document: Undo returns from it and the checks run on it. */
  committed: FaceDoc | null;
  undo: FaceDoc[];
  redo: FaceDoc[];
  /** The two-step button armed for a second press, if any. */
  armed: string | null;
  /** "Check all four" results, while shown. */
  check: CheckRow[] | null;
  announcement: Announcement;
  /** Where the server's last refusal points, until the next committed change. */
  serverAt: string | null;
}

export type DraftAction =
  | { type: 'show'; view: EditorView }
  | { type: 'load'; doc: FaceDoc }
  | { type: 'commit'; doc: FaceDoc; announce?: string | undefined; place?: Partial<Place> }
  | { type: 'drag'; doc: FaceDoc }
  | { type: 'undo' }
  | { type: 'redo' }
  | { type: 'keepUndoable'; before: FaceDoc | null }
  | { type: 'select'; index: number }
  | { type: 'place'; place: Partial<Place> }
  | { type: 'page'; page: number }
  | { type: 'reveal'; at: string }
  | { type: 'arm'; key: string | null }
  | { type: 'check'; rows: CheckRow[] | null }
  | { type: 'announce'; text: string }
  | { type: 'serverAt'; at: string | null };

export const initialDraft = (): DraftState => ({
  view: 'face',
  doc: null,
  committed: null,
  undo: [],
  redo: [],
  page: 0,
  selected: -1,
  tab: 'inspect',
  addMenuOpen: false,
  armed: null,
  check: null,
  announcement: { text: '', seq: 0 },
  serverAt: null,
});

const json = (value: unknown) => JSON.stringify(value);

function announce(state: DraftState, text: string): Announcement {
  return { text, seq: state.announcement.seq + 1 };
}

/** Keep the page and the selection inside the document. */
function clamp(state: DraftState): DraftState {
  const pages = state.doc?.pages;
  if (!pages) return state;
  const page = Math.min(state.page, pages.length - 1);
  const boxes = pages[page]?.containers.length ?? 0;
  const selected = state.selected >= boxes ? -1 : state.selected;
  return page === state.page && selected === state.selected ? state : { ...state, page, selected };
}

function commit(state: DraftState, action: Extract<DraftAction, { type: 'commit' }>): DraftState {
  const placed = { ...state, ...action.place, doc: action.doc };
  if (json(action.doc) === json(state.committed)) return clamp(placed);
  return clamp({
    ...placed,
    committed: action.doc,
    undo: (state.committed ? [...state.undo, state.committed] : state.undo).slice(-UNDO_LIMIT),
    redo: [],
    serverAt: null,
    announcement: action.announce ? announce(state, action.announce) : state.announcement,
  });
}

/** Go to what an `at` points at: its page and box, or the Theme tab. */
function reveal(state: DraftState, at: string): DraftState {
  if (/^rules/.test(at) || !state.doc) return state;
  const path = pathOf(at);
  const page = pageAt(at);
  const next = { ...state };
  if (page >= 0 && state.doc.pages[page]) next.page = page;
  if (path) {
    next.selected = path.i;
    next.tab = 'inspect';
  } else if (/^theme/.test(at)) next.tab = 'theme';
  return clamp(next);
}

export function draftReducer(state: DraftState, action: DraftAction): DraftState {
  switch (action.type) {
    case 'show':
      return { ...state, view: action.view };
    case 'load':
      return clamp({ ...state, doc: action.doc, committed: action.doc });
    case 'commit':
      return commit(state, action);
    case 'drag':
      return { ...state, doc: action.doc };
    case 'undo': {
      const previous = state.undo.at(-1);
      if (!previous || !state.committed) return state;
      return clamp({
        ...state,
        doc: previous,
        committed: previous,
        undo: state.undo.slice(0, -1),
        redo: [...state.redo, state.committed],
        announcement: announce(state, 'Undone'),
      });
    }
    case 'redo': {
      const next = state.redo.at(-1);
      if (!next || !state.committed) return state;
      return clamp({
        ...state,
        doc: next,
        committed: next,
        undo: [...state.undo, state.committed],
        redo: state.redo.slice(0, -1),
        announcement: announce(state, 'Redone'),
      });
    }
    case 'keepUndoable': {
      // A reset or revert on the server: the draft before it stays one Undo away.
      const changed = action.before && json(action.before) !== json(state.doc);
      return clamp({
        ...state,
        undo: changed && action.before ? [...state.undo, action.before] : state.undo,
        selected: -1,
      });
    }
    case 'select': {
      const box = state.doc?.pages[state.page]?.containers[action.index];
      const boxTab = state.tab === 'inspect' || state.tab === 'apps';
      return {
        ...state,
        selected: action.index,
        tab: action.index >= 0 && !boxTab ? 'inspect' : state.tab,
        announcement:
          action.index >= 0 && box ? announce(state, boxPlace(box)) : state.announcement,
      };
    }
    case 'place':
      return clamp({ ...state, ...action.place });
    case 'page': {
      const page = state.doc?.pages[action.page];
      if (!page || action.page === state.page) return state;
      return {
        ...state,
        page: action.page,
        selected: -1,
        addMenuOpen: false,
        announcement: announce(state, 'Editing ' + page.name),
      };
    }
    case 'reveal':
      return reveal(state, action.at);
    case 'arm':
      return { ...state, armed: action.key };
    case 'check':
      return { ...state, check: action.rows };
    case 'announce':
      return { ...state, announcement: announce(state, action.text) };
    case 'serverAt':
      return { ...state, serverAt: action.at };
  }
}
