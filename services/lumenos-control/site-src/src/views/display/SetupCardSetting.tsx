import { useRef, useState } from 'react';
import { api, errorCode, errorText, hasStatus } from '../../api/client';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import { useSession } from '../../hooks/useSession';
interface Setup {
  schema: 1;
  revision: number;
  show_setup: boolean;
  status: 'ready' | 'address_changed' | 'unavailable';
}
function valid(v: unknown): v is Setup {
  const s = v as Partial<Setup> | null;
  return (
    !!s &&
    s.schema === 1 &&
    Number.isSafeInteger(s.revision) &&
    typeof s.revision === 'number' &&
    s.revision >= 0 &&
    typeof s.show_setup === 'boolean' &&
    ['ready', 'address_changed', 'unavailable'].includes(s.status ?? '')
  );
}
/** Saved independently and immediately; a preference is not an on-glass acknowledgement. */
export function SetupCardSetting() {
  const { signin } = useSession();
  const [value, setValue] = useState<Setup | null>(null),
    [confirmed, setConfirmed] = useState(false),
    [busy, setBusy] = useState(false),
    [result, setResult] = useState('');
  const sending = useRef(false);
  const readError = useRef(false);
  const live = useLiveStatus<Setup>({
    path: '/owner/setup',
    accept: valid,
    canRead: () => !sending.current,
    apply: (next) => {
      setValue(next);
      setConfirmed(true);
      if (readError.current) setResult('');
      readError.current = false;
    },
    fail: (e) => {
      setConfirmed(false);
      readError.current = true;
      if (hasStatus(e, 401)) signin(errorText(e));
      else setResult(errorText(e));
    },
  });
  async function change(show: boolean) {
    if (sending.current || !confirmed || !value) return;
    sending.current = true;
    live.cancel();
    setBusy(true);
    readError.current = false;
    setResult('Saving setup-card preference…');
    try {
      const next = await api<unknown>('/owner/setup', 'PUT', {
        revision: value.revision,
        show_setup: show,
      });
      if (!valid(next)) throw new Error('The setup-card setting was not confirmed.');
      setValue(next);
      setConfirmed(true);
      setResult('Setup-card preference saved.');
    } catch (e) {
      setConfirmed(false);
      setResult(
        errorCode(e) === 'setup_revision_changed'
          ? 'This setting changed in another window. Check the current value, then try again.'
          : errorText(e),
      );
      if (hasStatus(e, 401)) signin(errorText(e));
      else
        try {
          const next = await api<unknown>('/owner/setup');
          if (valid(next)) {
            setValue(next);
            setConfirmed(true);
          }
        } catch {
          /* Passive refresh can recover; never claim a failed mutation saved. */
        }
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }
  return (
    <section className="setup-setting" aria-label="Setup card">
      <h2>Setup card</h2>
      <label className="check">
        <input
          type="checkbox"
          checked={value?.show_setup ?? false}
          ref={(node) => {
            if (node) node.indeterminate = !confirmed;
          }}
          disabled={busy || !confirmed}
          onChange={(e) => void change(e.target.checked)}
        />{' '}
        Show setup card on the mirror
      </label>
      <p className="hint">
        Changes save immediately. The address card can appear while the Mirror is idle; agent
        content, voice and sleep take priority.
      </p>
      <p className="setup-setting-state" role="status">
        {!confirmed
          ? 'Setup-card setting is not confirmed.'
          : value?.status === 'ready'
            ? 'The setup address is ready.'
            : value?.status === 'address_changed'
              ? 'The previous address is no longer assigned. The Mirror will not advertise it.'
              : 'The setup address is not ready; the Mirror will not advertise it yet.'}
      </p>
      {result ? (
        <p className="setup-setting-result" role="status">
          {result}
        </p>
      ) : null}
    </section>
  );
}
