// What the editor knows from the server: the catalog, the saved face and its revision, the
// history, the Mirror's clock, a running preview, and the conflict and saving flags.
import type { Catalog, FaceDoc } from '../model';
import type { HistoryEntry, MirrorClock } from '../types';

export interface Preview {
  /** Date.now() when the preview on the Mirror ends (0: none). */
  until: number;
  /** The page being previewed ('' when the server reported a preview it didn't name). */
  name: string;
}

export interface ServerState {
  /** True once the first GET /owner/face arrived (the roots stop being busy). */
  loaded: boolean;
  catalog: Catalog;
  revision: number;
  isDefault: boolean;
  history: HistoryEntry[];
  saved: FaceDoc | null;
  /** "<page id>/<box id>" of every saved box: saved boxes keep their names. */
  savedIds: ReadonlySet<string>;
  clock: MirrorClock | null;
  /** The revision the draft was edited from, and the one Save sends. */
  base: number | undefined;
  /** The face was saved elsewhere while this draft was open. */
  conflict: boolean;
  preview: Preview;
  saving: boolean;
}

export const initialServer = (): ServerState => ({
  loaded: false,
  catalog: { apps: {}, presets: {} },
  revision: 0,
  isDefault: false,
  history: [],
  saved: null,
  savedIds: new Set(),
  clock: null,
  base: undefined,
  conflict: false,
  preview: { until: 0, name: '' },
  saving: false,
});

/** Server state changes are plain field updates. */
export function serverReducer(state: ServerState, patch: Partial<ServerState>): ServerState {
  return { ...state, ...patch };
}
