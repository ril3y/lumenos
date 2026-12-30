// The Mirror page's live evidence, read only while the page is shown (passive reads that never
// extend the session): the renderer heartbeat, agent messages, presence and display state from
// /owner/state, and camera access from /owner/privacy. Each read keeps its last good value and
// says plainly when it fails. The saved face comes from the face editor, re-read on show. Camera
// access changes rarely and every owner request counts against the Mirror's per-address request
// limit, so it is read less often.
import { useState } from 'react';
import { errorText, hasStatus } from '../../api/client';
import type { OwnerState } from '../../api/types';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import { useOnShow } from '../../hooks/useOnShow';
import { useSession } from '../../hooks/useSession';
import { useEditorActions } from '../face/editor/useFaceEditor';
import { isPrivacyState, type SensorState } from '../privacy/types';
import type { LiveReading } from './liveState';

const PRIVACY_MS = 30000;

export interface Evidence<T> {
  value: T | null;
  /** The last read failed (value, if any, is older). */
  failed: boolean;
}

function isOwnerState(value: unknown): value is OwnerState {
  const v = value as OwnerState | null;
  return !!v && Array.isArray(v.keys) && !!v.settings;
}

function readingFrom(state: OwnerState): LiveReading {
  return {
    connected: !!state.face?.connected,
    showing: state.face?.showing ?? [],
    awake: state.display_awake === true,
    presence: state.presence ?? null,
  };
}

export function useMirrorLive() {
  const { signin } = useSession();
  const { reload } = useEditorActions();
  const [reading, setReading] = useState<Evidence<LiveReading>>({ value: null, failed: false });
  const [camera, setCamera] = useState<Evidence<SensorState>>({ value: null, failed: false });
  const [faceFailed, setFaceFailed] = useState(false);
  const unauthorized = (error: unknown) => {
    if (hasStatus(error, 401)) signin(errorText(error));
  };

  useLiveStatus<OwnerState>({
    path: '/owner/state',
    accept: isOwnerState,
    canRead: () => true,
    apply: (next) => setReading({ value: readingFrom(next), failed: false }),
    fail: (error) => {
      unauthorized(error);
      setReading((last) => ({ ...last, failed: true }));
    },
  });

  useLiveStatus({
    path: '/owner/privacy',
    accept: isPrivacyState,
    canRead: () => true,
    intervalMs: PRIVACY_MS,
    apply: (next) => setCamera({ value: next.camera, failed: false }),
    fail: (error) => {
      unauthorized(error);
      setCamera((last) => ({ ...last, failed: true }));
    },
  });

  useOnShow(() => {
    void reload().then((ok) => setFaceFailed(!ok));
  });

  return { reading, camera, faceFailed };
}
