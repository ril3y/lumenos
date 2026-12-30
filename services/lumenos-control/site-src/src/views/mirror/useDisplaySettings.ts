// Form state and save for the Mirror page's display settings (ported from owner.js).
// The fields follow the last full /owner/state: every refresh (sign-in, save, key changes)
// resets them to the saved values, while Home's partial re-read leaves unsaved edits alone.
import { useState } from 'react';
import { api } from '../../api/client';
import type { OwnerState } from '../../api/types';
import { useAction } from '../../hooks/useAction';
import { useOwnerState } from '../../hooks/useOwnerState';
import { useSession } from '../../hooks/useSession';
import { textScaleValue } from './textSizes';

export interface DisplayFields {
  /** textScale as the select's option value, e.g. "1.25". */
  scale: string;
  units: string;
  /** idleSleepSec as typed (the number input's raw value). */
  sleep: string;
}

function fieldsFrom(state: OwnerState): DisplayFields {
  return {
    scale: textScaleValue(state.settings.textScale),
    units: state.settings.units,
    sleep: String(state.settings.idleSleepSec),
  };
}

export function useDisplaySettings() {
  const state = useOwnerState();
  const { refresh } = useSession();
  const { busy, run } = useAction();
  const [fields, setFields] = useState(() => fieldsFrom(state));
  const [loadedFrom, setLoadedFrom] = useState(state);

  // A new full state replaces the fields (adjusting state while rendering, not in an effect).
  if (loadedFrom !== state) {
    setLoadedFrom(state);
    setFields(fieldsFrom(state));
  }

  const change = (name: keyof DisplayFields, value: string) =>
    setFields((previous) => ({ ...previous, [name]: value }));

  const save = () =>
    run(async () => {
      const result = await api<{ idle_apply?: { state: string } }>('/owner/settings', 'PUT', {
        revision: state.revision,
        settings: {
          units: fields.units,
          idleSleepSec: Number(fields.sleep),
          textScale: Number(fields.scale),
        },
      });
      await refresh();
      if (result.idle_apply?.state !== 'applied')
        throw new Error(
          'Display settings saved, but the idle timer was not confirmed. Check backlight status and save again.',
        );
    });

  const saved = fieldsFrom(state);
  const dirty = (Object.keys(saved) as (keyof DisplayFields)[]).some(
    (name) => saved[name] !== fields[name],
  );

  return { fields, change, save, busy, dirty };
}
