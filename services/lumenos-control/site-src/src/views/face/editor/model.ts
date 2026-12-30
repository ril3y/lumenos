// Typed view of the shared face model (server/site/face-model.js). That file is byte-for-byte
// shared with the Mirror renderer and the Python server, so it is imported unchanged and only
// given types here.
import * as Raw from '@site/face-model.js';

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export type AppOptions = Record<string, string | number | boolean>;

export interface AppItem {
  app: string;
  opts: AppOptions;
}

export interface Visibility {
  when: 'always' | 'presence';
  holdS: number;
  fadeInMs: number;
  fadeOutMs: number;
  onUnknown: 'show' | 'hide';
}

export interface Cycle {
  dwellS: number;
  crossfadeMs: number;
}

export type Mode = 'stack' | 'cycle';
export type Align = 'start' | 'center' | 'end';

export interface Container extends Rect {
  id: string;
  z: number;
  mode: Mode;
  align: Align;
  cycle: Cycle | null;
  visibility: Visibility;
  apps: AppItem[];
}

export interface Page {
  id: string;
  name: string;
  containers: Container[];
}

export interface TimeRange {
  start: string;
  end: string;
  days: number[];
}

export interface Sleep extends TimeRange {
  enabled: boolean;
  wakeOnMotion: boolean;
}

export interface PageWindow extends TimeRange {
  page: string;
}

export interface MotionRule {
  page: string | null;
  holdS: number;
  fadeInMs: number;
  fadeOutMs: number;
}

export interface Rules {
  sleep: Sleep;
  windows: PageWindow[];
  motion: MotionRule;
}

export interface Colors {
  ink: string;
  soft: string;
  accent: string;
}

export interface Tint {
  color: string;
  alphaPct: number;
}

export interface Theme {
  preset: string;
  colors: Colors | null;
  font: string;
  clockWeight: number;
  tint: Tint | null;
}

export interface Canvas {
  w: number;
  h: number;
}

/** A schema-2 face document: pages plus their schedule and motion rules. */
export interface FaceDoc {
  schema: 2;
  canvas: Canvas;
  theme: Theme;
  pages: Page[];
  rules: Rules;
}

/** A schema-1-shaped view of one page (shares that page's container array). */
export interface PageDoc {
  schema: 1;
  canvas: Canvas;
  theme: Theme;
  containers: Container[];
}

export interface CatalogApp {
  role: string;
  slot: boolean;
  dropAtScale: number | null;
  minW: number | Record<string, number>;
  minWPerDay?: number;
  minH: Record<string, number> | Record<string, Record<string, number>>;
}

export interface Ladder {
  apps: string[];
  gap: number[];
}

export interface Catalog {
  apps: Record<string, CatalogApp>;
  presets: Record<string, Colors>;
  ladder?: Ladder | null;
  occludedByForeground?: string[];
}

export type Kind = 'slot' | 'guide' | 'ordinary';

/** A refusal exactly as the server replies it. */
export interface Refusal {
  error: string;
  at: string;
}

export interface Warning {
  warning: string;
  at: string;
}

export interface Dropped {
  i: number;
  app: string;
  why: string;
}

export interface Fit {
  shown: number[];
  dropped: Dropped[];
  overflow: boolean;
  level: number;
}

export interface LadderView {
  level: number;
  days: number;
  icons: boolean;
  lows: boolean;
  station: boolean;
  oneLine: boolean;
  curve: number;
}

export interface CycleState {
  index: number;
  since: number;
  paused: boolean;
}

export interface Guides {
  x: number[];
  y: number[];
}

export interface SnapTargets {
  x: number[];
  y: number[];
}

export interface Sample {
  clock: string;
  greeting: string;
  date: string;
  brief: string[];
  weather: { temp: string; desc: string; range: string } | null;
  forecast: [string, string, string, string][] | null;
  tides: { label: string; sub: string } | null;
}

export type Scenario = 'typical' | 'longest' | 'none';

export interface LocalTime {
  day: number;
  minute: number;
}

export interface ActivePage {
  page: string;
  asleep: boolean;
  why: string;
  nextBoundary: number | null;
}

export interface StripSegment {
  from: number;
  to: number;
  kind: 'sleep' | 'window' | 'home';
  page?: string;
}

export interface OptionSpec {
  /** Enum values. */
  e?: string[];
  /** Integer [min, max]. */
  i?: [number, number];
  /** Boolean. */
  b?: number;
}

export interface SimState {
  awake: boolean;
  quiet: boolean;
  stage: boolean;
  yielded: boolean;
  sig: string;
}

interface FaceModel {
  BANDS: number[];
  SCALES: number[];
  RHYTHM: number;
  COLUMN: number;
  LIMITS: { containers: number; placements: number; apps: number; minW: number; minH: number };
  LIMITS2: { pages: number; windows: number; containers: number; placements: number };
  WEEK: string[];
  SLOT_RECT: Record<string, { w: [number, number]; h: [number, number] }>;
  PRESETS: string[];
  WEIGHTS: number[];
  SCENE: Colors;
  TITLES: Record<string, string>;
  BLURBS: Record<string, string>;
  OPTS: Record<string, Record<string, OptionSpec>>;
  OPT_DEFAULTS: Record<string, AppOptions>;
  OPT_LABELS: Record<string, string>;
  CONTRAST_FLOOR: Record<keyof Colors, number>;
  SAMPLES: Record<Scenario, Sample>;

  canonical(value: unknown): string;
  luminance(hex: string): number;
  contrast(hex: string): number;
  tintSafe(tint: Tint | null): boolean;
  kind(c: Container, catalog: Catalog): Kind;
  slotApp(c: Container, catalog: Catalog): string | null;
  minW(a: AppItem, catalog: Catalog): number;
  minH(a: AppItem, catalog: Catalog, scale: number): number;
  pageName(value: string): boolean;
  validate(doc: FaceDoc, catalog: Catalog): Refusal | null;
  warnings(doc: FaceDoc, catalog: Catalog): Warning[];
  normalize(doc: unknown): FaceDoc;
  localTime(epochS: number, tz: string): LocalTime;
  activePage(
    face: FaceDoc,
    local: LocalTime & { clockValid: boolean },
    presence: { state: string; monoS: number; generation: number; lastMotionAgeS?: number },
    latch: null,
  ): ActivePage;
  trimName(value: string): string;
  addPage(doc: FaceDoc, catalog: Catalog, name: string): Page | null;
  duplicatePage(doc: FaceDoc, i: number): Page | null;
  removePage(doc: FaceDoc, i: number): boolean;
  movePage(doc: FaceDoc, i: number, d: number): boolean;
  moveApp(doc: PageDoc, catalog: Catalog, from: number, j: number, to: number, k: number): boolean;
  moveToNew(doc: PageDoc, catalog: Catalog, from: number, j: number, at: Point): Container | null;
  reorderApp(c: Container, j: number, d: number): boolean;
  clockText(time: string): string;
  rangeText(range: TimeRange): string;
  dayStrip(doc: FaceDoc, day: number): StripSegment[];
  overlapping(doc: PageDoc, catalog: Catalog, index: number, rect: Rect): string[];
  clampRect(r: Rect, mins: { w: number; h: number }): Rect;
  snapTargets(doc: PageDoc, skip: number): SnapTargets;
  snapMove(r: Rect, targets: SnapTargets): { rect: Rect; guides: Guides };
  snapResize(r: Rect, edges: string, targets: SnapTargets): { rect: Rect; guides: Guides };
  newContainer(doc: PageDoc, catalog: Catalog, app: string, at: Point): Container | null;
  placements(doc: PageDoc): number;
  placed(doc: PageDoc): Set<string>;
  hasData(app: string, scenario: Scenario): boolean;
  ladderBox(c: Container, catalog: Catalog): boolean;
  ladderView(catalog: Catalog, level: number): LadderView;
  appHeight(a: AppItem, catalog: Catalog, scale: number, w: number, level: number): number;
  fit(c: Container, catalog: Catalog, scale: number): Fit;
  cycleStep(
    state: CycleState | undefined,
    now: number,
    avail: boolean[],
    paused: boolean,
    dwellMs: number,
  ): CycleState;
  shown(c: Container, sim: SimState): boolean;
  fadeMs(v: Visibility, showing: boolean): number;
  yielded(c: Container, doc: PageDoc, catalog: Catalog, foreground: boolean): boolean;
  clone<T>(value: T): T;
}

export interface Point {
  x: number;
  y: number;
}

export const M = Raw as unknown as FaceModel;
