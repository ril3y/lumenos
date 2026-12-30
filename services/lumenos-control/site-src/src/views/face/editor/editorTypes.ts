// What the face editor offers its components: a read-only snapshot of the draft and the
// server state (FaceEditor) and stable actions (EditorActions).
import type { Outcome, EditTarget } from './commands/outcome';
import type { FocusOptions } from './useFocusTargets';
import type { Catalog, Container, FaceDoc, Kind, Page, Refusal, Warning } from './model';
import type { DraftState } from './state/draft';
import type { ServerState } from './state/server';
import type { AppDrag, EditorView, SideTab } from './types';

export interface FaceEditor
  extends
    Omit<DraftState, 'undo' | 'redo' | 'committed' | 'page'>,
    Omit<ServerState, 'savedIds' | 'base'> {
  /** Index of the page being edited. */
  pageIndex: number;
  /** The page being edited (undefined until the face loads). */
  currentPage: Page | undefined;
  /** Its boxes. */
  boxes: readonly Container[];
  canUndo: boolean;
  canRedo: boolean;
  /** The draft differs from the saved face. */
  dirty: boolean;
  /** The draft's first refusal, as the server would reply it. */
  error: Refusal | null;
  warnings: Warning[];
  /** The `at` marked invalid: a server refusal, else the local check's. */
  invalidAt: string | null;
  kindOf: (box: Container) => Kind;
  nameOf: (box: Container) => string;
  /** Saved boxes keep their names; slots and guides are never renamed. */
  isNamed: (box: Container) => boolean;
  /** aria-invalid for the field at `at`. */
  invalid: (at: string) => 'true' | undefined;
  describe: (refusal: { error: string | undefined; at: string }) => string;
}

/** The editor once the face has loaded (inside an editor root). */
export interface LoadedFaceEditor extends FaceEditor {
  doc: FaceDoc;
  currentPage: Page;
}

export interface EditOptions {
  /** Announced instead of the box's new position. */
  announce?: string;
  /** Focus this `at` once the change is drawn. */
  focus?: string;
}

export interface EditorActions {
  /** The latest draft, page and catalog (for commands run from event handlers). */
  target: () => EditTarget;
  catalog: () => Catalog;
  /** Show a command's refusal, or commit its change (announce, status, place, focus). */
  apply: (outcome: Outcome) => void;
  /** Change a copy of the draft and commit it, announcing `what`. */
  edit: (
    what: string | undefined,
    change: (doc: FaceDoc) => void,
    options?: Pick<EditOptions, 'focus'>,
  ) => void;
  /** Change box `index` of the page and commit it (announces its position by default). */
  editBox: (index: number, change: (box: Container) => void, options?: EditOptions) => void;
  /** Show a dragged box's position without committing it. */
  drag: (doc: FaceDoc) => void;
  /** Commit what the drag left, announcing `what`. */
  endDrag: (what: string) => void;
  undo: () => void;
  redo: () => void;
  select: (index: number) => void;
  /** Select box `index`, show its Box tab and focus its X field. */
  inspectBox: (index: number) => void;
  setTab: (tab: SideTab) => void;
  setPage: (page: number) => void;
  setAddMenu: (open: boolean) => void;
  /** Two-step buttons: arm `key` for 5 s, or disarm (null). */
  arm: (key: string | null) => void;
  showChecks: () => void;
  closeChecks: () => void;
  /** Go to what an `at` points at: its view, page, box and field. */
  reveal: (at: string | null | undefined) => void;
  /** Ref callback registering a focus target under `key` (a field's `at`, or a control key). */
  focusTarget: (key: string) => (element: HTMLElement | null) => (() => void) | undefined;
  focus: (key: string, options?: FocusOptions) => boolean;
  status: (text: string, tone?: 'info' | 'error') => void;

  /** Show the editor in `view`, then re-read the face (keeping a dirty draft). */
  mount: (view: EditorView) => void;
  /** Re-read the face without showing the editor (the Mirror page's live view); false on failure. */
  reload: () => Promise<boolean>;
  save: () => void;
  loadTheirs: () => void;
  overwrite: () => void;
  /** Reset or revert on the server; the draft before it stays one Undo away. */
  post: (path: string, body: unknown, done: string) => void;
  showOnMirror: () => void;
  clearPreview: () => void;
  revertToSaved: () => void;

  /** The app being dragged from the palette or an inspector row (HTML drag and drop). */
  startAppDrag: (drag: AppDrag) => void;
  endAppDrag: () => void;
  appDrag: () => AppDrag | null;
}
