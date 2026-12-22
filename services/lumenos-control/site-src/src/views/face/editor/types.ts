// Shared types of the face editor (Face, Schedules and Motion edit one document).
import type { Method } from '../../../api/client';
import type { StatusFn } from '../../../status/StatusContext';
import type { Catalog, Point, Rect } from './model';

/** The three views the editor is shown in. */
export type EditorView = 'face' | 'schedules' | 'motion';

/** The element id of each view's editor root. */
export const ROOT_IDS: Readonly<Record<EditorView, string>> = {
  face: 'fe',
  schedules: 'fe-schedules',
  motion: 'fe-motion',
};

export type SideTab = 'inspect' | 'apps' | 'theme' | 'history';
export type Overlay = 'none' | 'toasts' | 'main' | 'stage';
export type Presence = 'present' | 'absent' | 'unknown';

/** What the editor needs from the owner site. */
export interface EditorContext {
  api: <T>(path: string, method?: Method, body?: unknown) => Promise<T>;
  status: StatusFn;
  signin: (message: string) => void;
}

export interface HistoryEntry {
  revision: number;
  ts: number;
}

export interface MirrorClock {
  epochS: number;
  tz: string;
  clockValid: boolean;
  /** Date.now() when the reading arrived. */
  at: number;
}

/** GET /owner/face. */
export interface FaceReply {
  revision: number;
  isDefault: boolean;
  face: unknown;
  default: unknown;
  catalog: Catalog;
  history?: HistoryEntry[];
  preview?: { active: boolean; expiresInS: number };
  mirrorTime?: { epochS: number; tz: string; clockValid: boolean } | null;
}

/** A pointer drag of a box (move) or of one of its handles (resize). */
export interface BoxDrag {
  i: number;
  id: string;
  el: HTMLElement;
  /** '' for a move, else the handle's edges, e.g. 'nw'. */
  edge: string;
  p: Point;
  rect: Rect;
  last: Rect;
  moved: boolean;
  warned: boolean;
  blocked: boolean;
  /** Paint order frozen for the drag, so the captured element never moves in the DOM. */
  order: number[];
}

/** An HTML drag of an app from the palette or an inspector row. */
export interface AppDrag {
  app: string;
  from?: { i: number; j: number } | undefined;
}

/** One line of "Check all four". */
export interface CheckRow {
  label: string;
  text: string;
}
