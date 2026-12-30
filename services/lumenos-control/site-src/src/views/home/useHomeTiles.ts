// The rest of Home's tiles: what the schedule shows now, updates, and camera & microphone. Read
// passively (the idle session is not extended) when Home is shown and on return to the tab, at
// most every 15 s (each read reaches root helpers), and on every Refresh; nothing polls. A failed read only makes its tile say so: sign-in and the status
// line belong to the summary's /owner/state read (useHomeSummary).
import { useRef, useState } from 'react';
import { api } from '../../api/client';
import { useDocumentVisibility } from '../../hooks/useDocumentVisibility';
import { useLatest } from '../../hooks/useLatest';
import { useOnShow } from '../../hooks/useOnShow';
import { useView } from '../../hooks/useView';
import type { FaceReply } from '../face/editor/types';
import { isPrivacyState, type PrivacyState } from '../privacy/types';
import type { UpdatesStatus } from '../updates/types';
import { mirrorNow, type MirrorNow } from './mirrorNow';

/** undefined: not read yet; null: the read failed or the reply was not understood. */
export interface HomeTiles {
  mirror: MirrorNow | null | undefined;
  updates: UpdatesStatus | null | undefined;
  privacy: PrivacyState | null | undefined;
}

async function passive<T>(path: string, accept: (v: unknown) => T | null): Promise<T | null> {
  try {
    return accept(await api<unknown>(path, 'GET', undefined, { passive: true }));
  } catch {
    return null;
  }
}

const asUpdates = (v: unknown) => {
  const u = v as UpdatesStatus | null;
  return u && typeof u === 'object' && u.ui && u.os ? u : null;
};
const asMirror = (v: unknown) => {
  try {
    return v && typeof v === 'object' ? mirrorNow(v as FaceReply) : null;
  } catch {
    return null;
  }
};
const asPrivacy = (v: unknown) => (isPrivacyState(v) ? v : null);

/** Shows and tab returns closer together than this reuse the last reading. */
const MIN_INTERVAL_MS = 15_000;

export function useHomeTiles() {
  const { active } = useView();
  const isActive = useLatest(active);
  const [tiles, setTiles] = useState<HomeTiles>({
    mirror: undefined,
    updates: undefined,
    privacy: undefined,
  });
  const generation = useRef(0);
  const lastRead = useRef(-Infinity);

  /** `force`: the owner pressed Refresh. */
  async function read(force = false): Promise<void> {
    const now = performance.now();
    if (!force && now - lastRead.current < MIN_INTERVAL_MS) return;
    lastRead.current = now;
    const mine = ++generation.current;
    const [mirror, updates, privacy] = await Promise.all([
      passive('/owner/face', asMirror),
      passive('/owner/updates', asUpdates),
      passive('/owner/privacy', asPrivacy),
    ]);
    if (mine === generation.current) setTiles({ mirror, updates, privacy });
  }

  useOnShow(() => void read());

  useDocumentVisibility((tabVisible) => {
    if (tabVisible && isActive.current) void read();
  });

  return { tiles, read };
}
