// State and server calls for the Services view (ported from services.js).
// Status refreshes passively while visible, as well as on show and Refresh. While a read or change runs, every control is
// disabled; row controls come back only with a freshly read list, Refresh after every read.
import { useRef, useState } from 'react';
import { api, errorCode, errorText, hasStatus } from '../../api/client';
import { useOnShow } from '../../hooks/useOnShow';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { useStatus } from '../../hooks/useStatus';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import type { Tone } from '../../status/StatusContext';
import { blockersOf, conflictMessage, sensorOf, serviceErrorMessage, turnsOn } from './messages';
import type { ServiceChange, ServiceRow, ServicesReply } from './types';

/** The line in the bar (.svc-result), with "Turn off <name>" buttons after a conflict. */
export interface ServicesResult {
  text: string;
  tone: Tone | undefined;
  fixes: readonly ServiceRow[];
}

const PASSWORD_CODES = ['login_failed', 'service_password_required'];

function checkedTime(): string {
  return new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

function evidenceRows(value: ServicesReply) {
  return value.services.map((row) =>
    row.id === 'dim' ? { ...row, presence_status: value.presence?.status ?? 'unavailable' } : row,
  );
}

export function useServices() {
  const status = useStatus();
  const { signin } = useSession();
  const { withPassword } = usePassword();

  /** null until the first successful read. */
  const [rows, setRows] = useState<ServiceRow[] | null>(null);
  /** A request is in flight (aria-busy). */
  const [busy, setBusy] = useState(false);
  /** Row controls are disabled: set by any request, cleared only by a successful read. */
  const [locked, setLocked] = useState(false);
  /** Refresh is disabled: set by any request, cleared when a read finishes. */
  const [refreshLocked, setRefreshLocked] = useState(false);
  /** The last read failed: state chips show "Not checked". */
  const [unchecked, setUnchecked] = useState(false);
  const [result, setResult] = useState<ServicesResult>({ text: '', tone: undefined, fixes: [] });
  /** Per-row feedback line (.svc-feedback), by service id. Cleared by each successful read. */
  const [feedback, setFeedback] = useState<Readonly<Record<string, string>>>({});
  /** Details open state by service id; survives refreshes. */
  const [openDetails, setOpenDetails] = useState<ReadonlySet<string>>(() => new Set());

  // Read synchronously by click handlers and async continuations.
  const busyRef = useRef(false);
  const rowsRef = useRef<ServiceRow[]>([]);

  const live = useLiveStatus<ServicesReply>({
    path: '/owner/services',
    accept: (v): v is ServicesReply => !!v && Array.isArray((v as ServicesReply).services),
    canRead: () => !busyRef.current,
    apply: (v) => {
      const next = evidenceRows(v);
      rowsRef.current = next;
      setRows(next);
      setLocked(false);
      setUnchecked(false);
      setResult((old) =>
        old.tone === 'error'
          ? old
          : { text: 'Checked ' + checkedTime() + '.', tone: 'info', fixes: [] },
      );
    },
    fail: (e) => {
      setLocked(true);
      setUnchecked(true);
      if (hasStatus(e, 401)) signin(errorText(e));
      else showResult(serviceErrorMessage(e) + ' Refresh to check its status.', 'error');
    },
  });

  function lock(): void {
    busyRef.current = true;
    live.cancel();
    setBusy(true);
    setLocked(true);
    setRefreshLocked(true);
  }

  function unlock(): void {
    busyRef.current = false;
    setBusy(false);
  }

  function showResult(text: string, tone: Tone, fixes: readonly ServiceRow[] = []): void {
    setResult({ text, tone, fixes });
  }

  function setRowFeedback(id: string, text: string): void {
    setFeedback((current) => ({ ...current, [id]: text }));
  }

  async function read(): Promise<boolean> {
    if (busyRef.current) return false;
    lock();
    showResult('Checking services…', 'info');
    try {
      const value = await api<ServicesReply>('/owner/services');
      if (!Array.isArray(value.services)) {
        throw new Error('The service list was not received. Refresh to try again.');
      }
      const next = evidenceRows(value);
      rowsRef.current = next;
      setRows(next);
      setLocked(false);
      setUnchecked(false);
      setFeedback({});
      showResult('Checked ' + checkedTime() + '.', 'info');
      return true;
    } catch (error) {
      setUnchecked(true);
      if (hasStatus(error, 401)) signin(errorText(error));
      else {
        showResult(
          serviceErrorMessage(error) + ' Controls stay unavailable until the status is checked.',
          'error',
        );
      }
      return false;
    } finally {
      unlock();
      setRefreshLocked(false);
    }
  }

  async function change(row: ServiceRow, body: ServiceChange, verb: string): Promise<void> {
    if (busyRef.current) return;
    const sensor = sensorOf(row);
    const needsPassword = !!sensor && turnsOn(body);
    let message: string;
    let failed = false;
    let conflicted = false;

    const run = async (password?: string): Promise<unknown> => {
      lock();
      setRowFeedback(row.id, 'Applying…');
      try {
        return await api(
          '/owner/services/' + row.id,
          'POST',
          password ? { ...body, password } : body,
        );
      } catch (error) {
        if (needsPassword && PASSWORD_CODES.includes(errorCode(error) ?? '')) {
          setRowFeedback(row.id, '');
          showResult('Password not confirmed.', 'error');
        }
        throw error;
      } finally {
        unlock();
      }
    };

    try {
      if (needsPassword) {
        const outcome = await withPassword(
          {
            why: row.name + ' will use the ' + sensor + '. Enter your Mirror password to confirm.',
            verb,
          },
          run,
        );
        if (!outcome.ok) {
          // Cancel/Escape: nothing more is sent. After a refused attempt, re-read the state.
          setRowFeedback(row.id, '');
          if (outcome.retried && (await read())) {
            showResult('Change cancelled. Nothing was changed.', 'info');
          }
          return;
        }
      } else {
        await run();
      }
      message = row.name + ': change confirmed.';
    } catch (error) {
      const code = errorCode(error);
      failed = true;
      conflicted = code === 'service_conflict';
      message = conflicted ? conflictMessage(row, rowsRef.current) : serviceErrorMessage(error);
      if (hasStatus(error, 401) && !PASSWORD_CODES.includes(code ?? '')) {
        signin(errorText(error));
      }
    }

    const checked = await read();
    if (!checked) {
      failed = true;
      message += ' Status could not be refreshed. Refresh before another change.';
    }
    const tone: Tone = failed ? 'error' : 'info';
    showResult(message, tone, checked && conflicted ? blockersOf(row, rowsRef.current) : []);
    status(message, tone);
    if (failed) setRowFeedback(row.id, message);
  }

  function toggleDetails(id: string, open: boolean): void {
    setOpenDetails((current) => {
      if (current.has(id) === open) return current;
      const next = new Set(current);
      if (open) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  useOnShow(() => void read());

  return {
    rows,
    busy,
    locked,
    refreshLocked,
    unchecked,
    result,
    feedback,
    openDetails,
    read,
    change: (row: ServiceRow, body: ServiceChange, verb: string) => void change(row, body, verb),
    toggleDetails,
  };
}
