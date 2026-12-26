import { useState } from 'react';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import type { ServiceRow } from '../services/types';
import { useSession } from '../../hooks/useSession';
import { hasStatus, errorText } from '../../api/client';

interface PowerStatus {
  idleSleepSec: number | null;
  requested_idle: number;
  error: string | null;
  service: ServiceRow;
}
export function BacklightStatus() {
  const { signin } = useSession();
  const [value, setValue] = useState<PowerStatus | null>(null);
  const [error, setError] = useState(false);
  useLiveStatus<PowerStatus>({
    path: '/owner/display',
    accept: (v): v is PowerStatus =>
      !!v &&
      typeof (v as PowerStatus).service?.active === 'string' &&
      typeof (v as PowerStatus).service?.available === 'boolean' &&
      typeof (v as PowerStatus).requested_idle === 'number' &&
      ((v as PowerStatus).idleSleepSec === null ||
        typeof (v as PowerStatus).idleSleepSec === 'number'),
    canRead: () => true,
    apply: (next) => {
      setValue(next);
      setError(false);
    },
    fail: (e) => {
      setError(true);
      if (hasStatus(e, 401)) signin(errorText(e));
    },
  });
  let text = 'Checking backlight control…';
  if (error)
    text = 'Backlight status is not confirmed. Try this page again when the Mirror responds.';
  else if (value) {
    const running = value.service.active === 'active';
    text = !value.service.available
      ? 'Backlight service is unavailable. '
      : running
        ? 'Backlight control is running. '
        : value.service.active === 'inactive'
          ? 'Backlight dimmer is ' + (value.service.mode === 'off' ? 'Off' : 'stopped') + '. '
          : 'Backlight service state: ' + value.service.active + '. ';
    if (value.error) text += 'The idle timer could not be read.';
    else if (value.idleSleepSec === null)
      text += 'The backlight service uses its configured default idle timer.';
    else text += 'Idle timer saved for backlight control: ' + value.idleSleepSec + ' seconds.';
    if (value.idleSleepSec !== null && value.idleSleepSec !== value.requested_idle)
      text +=
        ' The requested ' +
        value.requested_idle +
        ' seconds has not been written. Save settings to apply it.';
  }
  return (
    <p className="display-power hint" role="status">
      {text} <a href="#services">Manage services</a>
    </p>
  );
}
