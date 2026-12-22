// The face editor's state and its server/history logic (spec 7; pages, schedules and motion per
// face-pages spec section 8). One schema-2 draft is shared by the Face, Schedules and Motion
// views: one save bar, one revision, one undo history and one conflict banner.
//
// The draft is a plain mutable document, like the shared face-model helpers expect (addPage,
// moveApp… edit in place). Event handlers change it and then call commit(), which snapshots it
// into the undo history and notifies React. Components never mutate during render.
import { ApiError, errorCode, errorText, hasStatus } from '../../../api/client';
import { checkRows } from './checks';
import { ERR, pageAt, pathOf, windowNumber, ruleView } from './messages';
import {
  M,
  type Catalog,
  type Container,
  type CycleState,
  type FaceDoc,
  type Guides,
  type Kind,
  type Page,
  type PageDoc,
  type Refusal,
  type Scenario,
  type Warning,
} from './model';
import type {
  AppDrag,
  BoxDrag,
  CheckRow,
  EditorContext,
  EditorView,
  FaceReply,
  HistoryEntry,
  MirrorClock,
  Overlay,
  Presence,
  SideTab,
} from './types';

const KEY = 'lumenos-face-draft';
const UNDO = 100;
const json = (value: unknown) => JSON.stringify(value);

type Listener = () => void;
/** Work to do on the shown editor root after React has drawn the next change. */
type AfterDraw = (root: HTMLElement) => void;

export class FaceEditor {
  ctx: EditorContext;

  // Server state.
  catalog: Catalog = { apps: {}, presets: {} };
  revision = 0;
  isDefault = false;
  history: HistoryEntry[] = [];
  saved: FaceDoc | null = null;
  savedIds = new Set<string>();
  clock: MirrorClock | null = null;
  /** The revision the draft was edited from and the one Save sends. */
  base: number | undefined = undefined;
  conflict = false;
  previewUntil = 0;
  previewName = '';
  /** True once the first GET /owner/face arrived (the roots stop being busy). */
  loaded = false;

  // The draft and its history.
  draft: FaceDoc | null = null;
  mark = '';
  undoStack: string[] = [];
  redoStack: string[] = [];
  error: Refusal | null = null;
  warn: Warning[] = [];
  serverAt: string | null = null;
  focusAt: string | null = null;
  /** Retry of the request a 401 interrupted; runs after the next sign-in. */
  pending: (() => void) | null = null;
  saving = false;

  // Where the owner is.
  view: EditorView = 'face';
  page = 0;
  sel = -1;
  tab: SideTab = 'inspect';
  addMenu = false;
  confirm: string | null = null;
  private confirmTimer: number | undefined;
  check: CheckRow[] | null = null;
  live = { text: '', seq: 0 };

  // The simulator.
  scale = 1;
  scenario: Scenario = 'typical';
  awake = true;
  sig: Presence = 'present';
  overlay: Overlay = 'none';
  play = false;
  cyc: Record<string, CycleState> = {};
  vis: Record<string, boolean> = {};
  fades: Record<string, string> = {};
  private last: { awake: boolean; overlay: Overlay } = { awake: true, overlay: 'none' };
  /** Artboard scale (screen px per canvas px). */
  s = 0.33;
  drag: BoxDrag | null = null;
  dragApp: AppDrag | null = null;
  guides: Guides = { x: [], y: [] };
  private booted = false;

  // React plumbing.
  private listeners = new Set<Listener>();
  private afterDraw: AfterDraw[] = [];
  /** Bumps on every change React should draw. */
  version = 0;
  /**
   * Bumps when fields should show the model's values again (the old full re-render). Timer-driven
   * redraws (cycles) leave it alone so a field being typed in keeps its text.
   */
  sync = 0;

  constructor(ctx: EditorContext) {
    this.ctx = ctx;
  }

  subscribe = (listener: Listener) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getVersion = () => this.version;

  /** Ask React to draw the current state. */
  redraw(sync = true): void {
    this.version++;
    if (sync) this.sync++;
    for (const listener of [...this.listeners]) listener();
  }

  /** Run `fn` on the shown root once React has drawn the next change. */
  queueAfterDraw(fn: AfterDraw): void {
    this.afterDraw.push(fn);
  }

  /** Focus the element matching `selector` in the shown root after the next draw. */
  focusAfterDraw(selector: string, select = false): void {
    this.queueAfterDraw((root) => {
      const el = root.querySelector<HTMLElement>(selector);
      if (!el) return;
      el.focus();
      if (select && el instanceof HTMLInputElement) el.select();
    });
  }

  /** Focus the field carrying data-at={at} after the next draw. */
  focusField(at: string): void {
    this.focusAt = at;
  }

  /** Called by the shown root after each draw. */
  drawn(root: HTMLElement): void {
    const queued = this.afterDraw;
    this.afterDraw = [];
    for (const fn of queued) fn(root);
    // The old mark(): focus the field a check or a server refusal points at.
    if (this.focusAt) {
      const at = this.focusAt;
      const el =
        root.querySelector<HTMLElement>(`[data-at="${CSS.escape(at)}"]`) ||
        (pathOf(at) && root.querySelector<HTMLElement>('#fe-x'));
      this.focusAt = null;
      if (el) {
        el.scrollIntoView({ block: 'nearest' });
        el.focus();
      }
    }
  }

  // --- The page being edited --------------------------------------------------------------

  get doc(): FaceDoc {
    if (!this.draft) throw new Error('No face draft yet');
    return this.draft;
  }

  pg(): Page {
    return this.doc.pages[this.page]!;
  }

  cs(): Container[] {
    return this.pg().containers;
  }

  /** The `at` prefix of the page being edited. */
  pa(): string {
    return `pages[${this.page}].`;
  }

  box(i: number): Container | undefined {
    return this.cs()[i];
  }

  /** A schema-1-shaped view of the page, sharing its container array. */
  pageDoc(): PageDoc {
    const d = this.doc;
    return { schema: 1, canvas: d.canvas, theme: d.theme, containers: this.cs() };
  }

  kind(c: Container): Kind {
    return M.kind(c, this.catalog);
  }

  nameOf(c: Container): string {
    const k = this.kind(c);
    if (k === 'slot') return M.TITLES[M.slotApp(c, this.catalog) ?? ''] ?? '';
    if (k === 'guide') return 'Keep clear (' + c.id + ')';
    return c.id;
  }

  boxesAll(): number {
    return this.doc.pages.reduce((n, p) => n + p.containers.length, 0);
  }

  appsAll(): number {
    return this.doc.pages.reduce(
      (n, p) => n + p.containers.reduce((m, c) => m + c.apps.length, 0),
      0,
    );
  }

  isDirty(): boolean {
    return !!this.draft && !!this.saved && M.canonical(this.draft) !== M.canonical(this.saved);
  }

  /** The `at` currently marked invalid: a server refusal, else the local check's. */
  invalidAt(): string | null {
    return this.serverAt || (this.error && this.error.at) || null;
  }

  /** aria-invalid for an element carrying data-at={at}. */
  invalid(at: string): 'true' | undefined {
    const bad = this.invalidAt();
    if (!bad) return undefined;
    return at === bad || bad.startsWith(at + '.') || at.startsWith(bad + '.') ? 'true' : undefined;
  }

  /** A refusal as one line, prefixed with where it is. */
  describe(r: { error: string | undefined; at: string }): string {
    const d = this.doc;
    const p = pathOf(r.at);
    const page = d.pages[pageAt(r.at)];
    const c = p && page ? page.containers[p.i] : undefined;
    const at = r.at || '';
    let where = '';
    if (/^rules\.windows\[(\d+)\]/.test(at)) where = 'Page time ' + windowNumber(at) + ': ';
    else if (/^rules\.sleep/.test(at)) where = 'Sleep time: ';
    else if (/^rules\.motion/.test(at)) where = 'Motion: ';
    return (
      (page && d.pages.length > 1 ? page.name + ' · ' : '') +
      (c ? this.nameOf(c) + ': ' : '') +
      where +
      ((r.error && ERR[r.error]) || r.error)
    );
  }

  clampSel(): void {
    if (this.page >= this.doc.pages.length) this.page = this.doc.pages.length - 1;
    if (this.sel >= this.cs().length) this.sel = -1;
  }

  announce(text: string): void {
    this.live = { text, seq: this.live.seq + 1 };
  }

  status(text: string, tone?: 'info' | 'error'): void {
    this.ctx.status(text, tone);
  }

  // --- Rendering (the old render/renderBoard/visibility) -----------------------------------

  /** Re-check the draft, keep it in session storage and draw everything. */
  render(): void {
    if (!this.draft) return;
    this.clampSel();
    this.error = M.validate(this.draft, this.catalog);
    this.warn = M.warnings(this.draft, this.catalog);
    this.saving = false;
    if (this.view === 'face') this.visibility(true);
    this.persist();
    this.redraw();
  }

  /** The old renderBoard(): the artboard is drawn afresh, so fades start from rest. */
  renderBoard(): void {
    if (!this.draft) return;
    this.visibility(true);
    this.redraw();
  }

  /** The save bar only (Save stays disabled while a save runs until the bar is drawn again). */
  renderBar(): void {
    this.saving = false;
    this.redraw();
  }

  /** Visibility per spec 5: fade in/out at the box's own times; yield 300 ms; sleep 700 ms. */
  visibility(initial = false): void {
    if (!this.draft) return;
    const fg = this.overlay === 'main';
    const stage = this.overlay === 'stage';
    const reason =
      this.last.awake !== this.awake
        ? 'sleep'
        : this.last.overlay !== this.overlay
          ? 'yield'
          : 'presence';
    this.last = { awake: this.awake, overlay: this.overlay };
    const doc = this.pageDoc();
    for (const c of this.cs()) {
      const y = M.yielded(c, doc, this.catalog, fg);
      const on = this.shown(c, stage, y);
      if (!initial && this.vis[c.id] !== on) {
        const ms =
          reason === 'sleep' ? 700 : reason === 'yield' || y ? 300 : M.fadeMs(c.visibility, on);
        this.fades[c.id] = ms + 'ms';
      } else if (initial) this.fades[c.id] = '0ms';
      this.vis[c.id] = on;
    }
  }

  shown(c: Container, stage = this.overlay === 'stage', y?: boolean): boolean {
    const yielded = y ?? M.yielded(c, this.pageDoc(), this.catalog, this.overlay === 'main');
    return M.shown(c, { awake: this.awake, quiet: false, stage, yielded, sig: this.sig });
  }

  /** Whether a box is shown in the simulator right now (as last computed). */
  isShown(c: Container): boolean {
    return this.vis[c.id] ?? this.shown(c);
  }

  /** Advance cycling boxes (every 250 ms while Play cycles is on). */
  tick = (): void => {
    if (!this.draft || !this.play) return;
    const now = performance.now();
    const fg = this.overlay === 'main';
    const doc = this.pageDoc();
    let changed = false;
    for (const c of this.cs()) {
      if (c.mode !== 'cycle' || !c.cycle || this.kind(c) !== 'ordinary') continue;
      const paused = !this.awake || this.overlay === 'stage' || M.yielded(c, doc, this.catalog, fg);
      const prev = this.cyc[c.id];
      const st = M.cycleStep(prev, now, this.avails(c), paused, c.cycle.dwellS * 1000);
      this.cyc[c.id] = st;
      if (!prev || prev.index !== st.index) changed = true;
    }
    if (changed) this.redraw(false);
  };

  /** Which of a box's apps have sample data and are not dropped (cycle skip rules). */
  avails(c: Container): boolean[] {
    const f = M.fit(c, this.catalog, this.scale);
    return c.apps.map(
      (a, j) => M.hasData(a.app, this.scenario) && !f.dropped.some((d) => d.i === j),
    );
  }

  // --- History ----------------------------------------------------------------------------

  /** Snapshot before each committed change. */
  commit(what?: string): void {
    const now = json(this.draft);
    if (now === this.mark) return this.render();
    this.undoStack.push(this.mark);
    if (this.undoStack.length > UNDO) this.undoStack.shift();
    this.redoStack = [];
    this.mark = now;
    this.serverAt = null;
    if (what) this.announce(what);
    this.render();
  }

  /** Change box `i` and commit it, announcing `what` (by default its new position). */
  editBox(i: number, fn: (c: Container) => void, what?: string): void {
    const c = this.box(i);
    if (!c) return;
    fn(c);
    this.commit(what ?? this.where(c));
  }

  /** Change the draft and commit it, announcing `what`. */
  edit(what: string | undefined, fn: (doc: FaceDoc) => void): void {
    fn(this.doc);
    this.commit(what);
  }

  undo = (): void => {
    const prev = this.undoStack.pop();
    if (prev === undefined) return;
    this.redoStack.push(this.mark);
    this.mark = prev;
    this.draft = JSON.parse(prev) as FaceDoc;
    this.clampSel();
    this.announce('Undone');
    this.render();
  };

  redo = (): void => {
    const next = this.redoStack.pop();
    if (next === undefined) return;
    this.undoStack.push(this.mark);
    this.mark = next;
    this.draft = JSON.parse(next) as FaceDoc;
    this.clampSel();
    this.announce('Redone');
    this.render();
  };

  persist(): void {
    try {
      if (this.isDirty())
        sessionStorage.setItem(KEY, json({ revision: this.base, face: this.draft }));
      else sessionStorage.removeItem(KEY);
    } catch {
      // Storage may be unavailable (private mode); the draft just isn't kept across reloads.
    }
  }

  // --- Selection and navigation -----------------------------------------------------------

  where(c: Container): string {
    return `${c.id}: x ${c.x} y ${c.y} w ${c.w} h ${c.h}`;
  }

  select(i: number): void {
    this.sel = i;
    if (i >= 0 && this.tab !== 'inspect' && this.tab !== 'apps') this.tab = 'inspect';
    const c = this.box(i);
    if (i >= 0 && c) this.announce(this.where(c));
    this.redraw();
  }

  setTab(tab: SideTab): void {
    this.tab = tab;
    this.redraw();
  }

  /** Go to what an `at` points at: its page, box and field (in the view that edits it). */
  reveal(target: string | null | undefined): void {
    const at = target || '';
    if (/^rules/.test(at)) {
      this.focusAt = at;
      if (this.view !== ruleView(at)) {
        location.hash = '#' + ruleView(at);
        return;
      }
      return this.render();
    }
    const p = pathOf(at);
    const n = pageAt(at);
    if (n >= 0 && this.doc.pages[n]) this.page = n;
    if (p) {
      this.sel = p.i;
      this.tab = 'inspect';
    } else if (/^theme/.test(at)) this.tab = 'theme';
    this.focusAt = at;
    if (this.view !== 'face') {
      location.hash = '#face';
      return;
    }
    this.render();
  }

  /** Two-step confirm buttons: the first press arms `key` for 5 s. */
  arm(key: string): void {
    this.confirm = key;
    window.clearTimeout(this.confirmTimer);
    this.confirmTimer = window.setTimeout(() => {
      this.confirm = null;
      this.redraw(false);
    }, 5000);
    this.focusAfterDraw(`[data-confirm="${CSS.escape(key)}"]`);
    this.redraw();
  }

  /** The retry a 401 left behind, once. */
  takePending(): (() => void) | null {
    const pending = this.pending;
    this.pending = null;
    return pending;
  }

  startAppDrag(drag: AppDrag): void {
    this.dragApp = drag;
  }

  endAppDrag(): void {
    this.dragApp = null;
  }

  /** The second press of an armed button (it shows its label again with the next draw). */
  disarm(): void {
    this.confirm = null;
  }

  // --- Server -----------------------------------------------------------------------------

  /** Show the editor in `view`, then re-read the face (keeping a dirty draft). */
  async mount(view: EditorView, textScale: number): Promise<void> {
    if (!this.booted) {
      this.booted = true;
      this.scale = textScale || 1;
    }
    this.view = view;
    this.redraw();
    try {
      await this.refresh(!!this.draft && this.isDirty());
    } catch (error) {
      if (hasStatus(error, 401))
        this.ctx.signin('Your session ended. Sign in again to edit the face.');
      else this.status(errorText(error) || 'Could not load the face editor.', 'error');
    }
  }

  /**
   * Re-read the face. A kept draft over a face saved elsewhere keeps its old base and raises the
   * conflict banner, so Save can never silently overwrite it.
   */
  async refresh(keepDraft = false): Promise<void> {
    const v = await this.ctx.api<FaceReply>('/owner/face');
    this.catalog = v.catalog;
    this.revision = v.revision;
    this.isDefault = v.isDefault;
    this.history = v.history || [];
    const saved = M.normalize(v.face);
    this.saved = saved;
    this.savedIds = new Set(saved.pages.flatMap((p) => p.containers.map((c) => p.id + '/' + c.id)));
    if (v.preview && v.preview.active) this.previewUntil = Date.now() + v.preview.expiresInS * 1000;
    this.clock = v.mirrorTime ? { ...v.mirrorTime, at: Date.now() } : null;
    let draft: FaceDoc | null = keepDraft ? this.draft : null;
    if (
      draft &&
      this.base !== undefined &&
      this.base !== v.revision &&
      M.canonical(M.normalize(draft)) !== M.canonical(saved)
    ) {
      this.conflict = true;
      this.status(ERR.face_revision_changed!, 'error');
    } else this.base = v.revision;
    if (!draft) {
      try {
        const d = JSON.parse(sessionStorage.getItem(KEY) || 'null') as {
          revision?: number;
          face?: unknown;
        } | null;
        if (d && d.revision === this.revision && d.face) {
          draft = M.normalize(d.face);
          this.status('Restored your unsaved face draft.');
        }
      } catch {
        // A broken stored draft is ignored.
      }
    }
    if (!draft) this.conflict = false;
    this.draft = M.normalize(draft || saved);
    this.mark = json(this.draft);
    this.clampSel();
    this.loaded = true;
    this.render();
  }

  /** Run a server request: 401 keeps the draft and retries after sign-in; refusals are shown. */
  async run(fn: () => Promise<void>): Promise<void> {
    try {
      return await fn();
    } catch (error) {
      if (hasStatus(error, 401)) {
        this.pending = () => void this.run(fn);
        this.persist();
        this.ctx.signin('Your session ended. Sign in again; your face draft is kept.');
        return;
      }
      const code = errorCode(error);
      if (code === 'face_revision_changed') {
        this.conflict = true;
        this.renderBar();
        this.status(ERR.face_revision_changed!, 'error');
        return;
      }
      const at = error instanceof ApiError ? error.at : undefined;
      if (at !== undefined && at !== null) {
        this.serverAt = String(at);
        this.reveal(String(at));
        this.status(this.describe({ error: code, at: String(at) }), 'error');
        return;
      }
      this.status((code && ERR[code]) || errorText(error), 'error');
    }
  }

  save = (revision?: number): Promise<void> | undefined => {
    if (this.error) {
      this.status(this.describe(this.error), 'error');
      return;
    }
    this.saving = true;
    this.redraw(false);
    return this.run(async () => {
      const body = { revision: revision ?? this.base, face: this.draft };
      const r = await this.ctx.api<{ revision: number }>('/owner/face', 'PUT', body);
      this.conflict = false;
      this.revision = this.base = r.revision;
      sessionStorage.removeItem(KEY);
      await this.refresh(true);
      this.status('Saved. The Mirror shows it within a few seconds.');
    }).finally(() => this.renderBar());
  };

  loadTheirs = (): Promise<void> =>
    this.run(async () => {
      const v = await this.ctx.api<FaceReply>('/owner/face');
      this.conflict = false;
      this.revision = this.base = v.revision;
      this.draft = M.normalize(v.face);
      this.sel = -1;
      this.clampSel();
      this.commit('Loaded the saved face');
      await this.refresh(true);
      this.status('Loaded the face saved in the other window. Undo brings your draft back.');
    });

  overwrite = (): Promise<void> =>
    this.run(async () => {
      const v = await this.ctx.api<FaceReply>('/owner/face');
      this.conflict = false;
      await this.save(v.revision);
    });

  /** Reset or revert on the server; the draft before it stays one Undo away. */
  post(path: string, body: unknown, done: string): Promise<void> {
    return this.run(async () => {
      await this.ctx.api(path, 'POST', body);
      this.conflict = false;
      sessionStorage.removeItem(KEY);
      const before = this.draft;
      await this.refresh();
      if (json(before) !== json(this.draft)) {
        this.undoStack.push(json(before));
        this.mark = json(this.draft);
      }
      this.sel = -1;
      this.render();
      this.status(done);
    });
  }

  /** Preview: the page being edited (Home from Schedules and Motion) on the Mirror. */
  showOnMirror = (): Promise<void> | undefined => {
    if (this.error) {
      this.status(this.describe(this.error), 'error');
      return;
    }
    const page = this.view === 'face' ? this.pg() : this.doc.pages[0]!;
    return this.run(async () => {
      const r = await this.ctx.api<{ expiresInS?: number }>('/owner/face/preview', 'POST', {
        face: this.draft,
        page: page.id,
      });
      this.previewUntil = Date.now() + (r.expiresInS || 120) * 1000;
      this.previewName = page.name;
      this.redraw(false);
      this.status(
        'Showing ' +
          page.name +
          ' on the Mirror for two minutes. Schedules and motion are paused while it shows.',
      );
    });
  };

  clearPreview = (): Promise<void> =>
    this.run(async () => {
      await this.ctx.api('/owner/face/preview/clear', 'POST', {});
      this.previewUntil = 0;
      this.redraw(false);
      this.status('The Mirror is back to the saved face.');
    });

  revertToSaved = (): void => {
    if (!this.saved) return;
    this.draft = M.clone(this.saved);
    this.sel = -1;
    this.clampSel();
    this.commit('Reverted to saved');
    this.status('Back to the saved face. Undo restores your draft.');
  };

  // --- Simulator --------------------------------------------------------------------------

  togglePlay = (): void => {
    this.play = !this.play;
    this.cyc = {};
    this.renderBoard();
  };

  setScale(value: number): void {
    this.scale = value;
    this.renderBoard();
  }

  setScenario(value: Scenario): void {
    this.scenario = value;
    this.cyc = {};
    this.renderBoard();
  }

  setAwake(awake: boolean): void {
    this.awake = awake;
    this.visibility();
    this.redraw();
  }

  setPresence(sig: Presence): void {
    this.sig = sig;
    this.visibility();
    this.redraw();
  }

  setOverlay(overlay: Overlay): void {
    this.overlay = overlay;
    this.visibility();
    this.redraw();
  }

  /** "Check all four": what drops or overflows at each text size, as of now. */
  checkAll = (): void => {
    this.check = checkRows(this);
    this.redraw(false);
  };

  closeCheck = (): void => {
    this.check = null;
    this.redraw(false);
  };

  setBoardScale(s: number): void {
    if (s === this.s) return;
    this.s = s;
    this.redraw(false);
  }
}
