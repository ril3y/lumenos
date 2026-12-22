// Shared types of the face editor (Face, Schedules and Motion edit one document).
import type { Catalog } from './model';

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

/** An HTML drag of an app from the palette or an inspector row. */
export interface AppDrag {
  app: string;
  /** Where a placed app comes from (box index, position); absent for a new one. */
  from?: { i: number; j: number } | undefined;
}

/** One line of "Check all four". */
export interface CheckRow {
  label: string;
  text: string;
}
