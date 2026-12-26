import { useRef, useState } from 'react';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import type { ServiceRow } from '../services/types';
import { useSession } from '../../hooks/useSession';
import { api, hasStatus, errorText } from '../../api/client';
import { serviceErrorMessage } from '../services/messages';
interface PowerStatus {
  idleSleepSec: number | null;
  requested_idle: number;
  error: string | null;
  service: ServiceRow;
  presence_service?: ServiceRow;
  presence?: { status: string };
  display_awake?: boolean;
}
/** The same evidence and explicit action on Display and Schedules. Never enables a sensor. */
export function BacklightStatus({ sleep = false }: { sleep?: boolean }) {
  const { signin } = useSession();
  const [value, setValue] = useState<PowerStatus | null>(null);
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState('');
  const sending = useRef(false);
  useLiveStatus<PowerStatus>({
    path: '/owner/display',
    accept: (v): v is PowerStatus =>
      !!v &&
      typeof (v as PowerStatus).service?.active === 'string' &&
      typeof (v as PowerStatus).service?.available === 'boolean' &&
      typeof (v as PowerStatus).requested_idle === 'number' &&
      ((v as PowerStatus).idleSleepSec === null ||
        typeof (v as PowerStatus).idleSleepSec === 'number'),
    canRead: () => !sending.current,
    apply: (next) => {
      setValue(next);
      setError(false);
    },
    fail: (e) => {
      setError(true);
      if (hasStatus(e, 401)) signin(errorText(e));
    },
  });
  async function enable() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setResult('Turning on backlight control…');
    try {
      const reply = await api<{ service: ServiceRow }>('/owner/services/dim', 'POST', {
        mode: 'automatic',
      });
      if (reply.service?.active !== 'active' || reply.service.mode !== 'automatic')
        throw new Error('Backlight start was not confirmed. Check Services.');
      setValue((old) => (old ? { ...old, service: reply.service } : old));
      setResult('Backlight control is running.');
    } catch (e) {
      setError(true);
      setResult(serviceErrorMessage(e));
      if (hasStatus(e, 401)) signin(errorText(e));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }
  if (error)
    return (
      <div className="display-power" role="status">
        <p>
          Backlight status is not confirmed. <a href="#services">Check Services</a>.
        </p>
        {result ? <p className="power-result">Last request: {result}</p> : null}
      </div>
    );
  if (!value)
    return (
      <p className="display-power hint" role="status">
        Checking backlight control…
      </p>
    );
  const dim = value.service,
    presence = value.presence_service;
  const running = dim.active === 'active';
  const stopped = dim.available && ['inactive', 'failed'].includes(dim.active);
  let text = !dim.available
    ? 'Backlight service is unavailable. '
    : running
      ? 'Backlight control is running. '
      : dim.active === 'inactive'
        ? 'Backlight dimmer is ' + (dim.mode === 'off' ? 'Off' : 'stopped') + '. '
        : 'Backlight service state: ' + dim.active + '. ';
  if (!sleep) {
    text += value.error
      ? 'The idle timer could not be read.'
      : value.idleSleepSec === null
        ? 'The backlight service uses its configured default idle timer.'
        : 'Idle timer saved for backlight control: ' + value.idleSleepSec + ' seconds.';
    if (value.idleSleepSec !== null && value.idleSleepSec !== value.requested_idle)
      text +=
        ' The requested ' +
        value.requested_idle +
        ' seconds has not been written. Save settings to apply it.';
  }
  const blocked = presence?.privacy_blocked?.includes('camera');
  const missing =
    blocked ||
    presence?.active !== 'active' ||
    presence.mode === 'off' ||
    value.presence?.status !== 'fresh';
  return (
    <div className="display-power" role="status">
      <p className="hint">
        {text} <a href="#services">Manage services</a>
      </p>
      {sleep && stopped ? (
        <>
          <p>
            Backlight control is {dim.mode === 'off' ? 'off' : 'stopped'}, so the screen stays lit
            while the face sleeps.
          </p>
          <button
            type="button"
            className="secondary"
            disabled={busy || !dim.available || !['off', 'manual', 'automatic'].includes(dim.mode)}
            onClick={() => void enable()}
          >
            Turn on backlight control
          </button>
        </>
      ) : null}
      {(running || sleep) && missing ? (
        <p className="power-warning">
          {blocked
            ? 'Camera access is blocked.'
            : 'Fresh Motion & presence readings are unavailable.'}{' '}
          {sleep
            ? 'Wake on motion needs fresh Motion & presence readings, even when backlight control is off.'
            : 'Without fresh readings, the idle timer keeps the screen lit.'}{' '}
          <a href={blocked ? '#privacy' : '#services'}>
            {blocked ? 'Allow camera access' : 'Turn on Motion & presence'}
          </a>
          .
        </p>
      ) : null}
      {result ? <p className="power-result">Last request: {result}</p> : null}
    </div>
  );
}
