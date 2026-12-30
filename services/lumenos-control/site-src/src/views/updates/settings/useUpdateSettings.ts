// State and server calls for the update settings panel. Read on show and after every save
// attempt; nothing polls. A save never starts an update, and every success message is built from
// the document root returned, not from what was sent.
import { useEffect, useRef, useState } from 'react';
import { api, errorCode, errorText, hasStatus } from '../../../api/client';
import { useLatest } from '../../../hooks/useLatest';
import { useOnShow } from '../../../hooks/useOnShow';
import { usePassword } from '../../../hooks/usePassword';
import { useSession } from '../../../hooks/useSession';
import { useStatus } from '../../../hooks/useStatus';
import type { Tone } from '../../../status/StatusContext';
import {
  automaticBody,
  afterRefusal,
  automaticSaved,
  createFence,
  developerBody,
  developerSaved,
  parseSettings,
  refusalText,
  type AutomaticComponent,
  type Endpoint,
  type UpdateComponent,
  type UpdateSettings,
} from './model';

const PATH = '/owner/updates/settings';

export interface SettingsFeedback {
  text: string;
  tone: Tone | undefined;
}

const NONE: SettingsFeedback = { text: '', tone: undefined };
const UNREADABLE =
  'The Mirror returned update settings this page does not understand. Nothing was changed; refresh to try again.';

/** `refresh` changes when an update finished on this page: re-read the installed origin then. */
export function useUpdateSettings(refresh: number) {
  const { signin } = useSession();
  const { withPassword } = usePassword();
  const status = useStatus();
  const [value, setValue] = useState<UpdateSettings | null>(null);
  const [readError, setReadError] = useState('');
  const [feedback, setFeedbackState] = useState<SettingsFeedback>(NONE);
  const [locked, setLocked] = useState(false);
  const busy = useRef(false);
  const [fence] = useState(createFence);

  /**
   * Fresh settings from root; returns them, or null when they could not be read or were
   * overtaken. Outside a save, nothing is read while a save runs: the save re-reads itself.
   */
  async function read(fromSave = false): Promise<UpdateSettings | null> {
    if (busy.current && !fromSave) return null;
    const ticket = fence.take();
    try {
      const reply = await api(PATH);
      if (!fence.isLatest(ticket)) return null;
      const next = parseSettings(reply);
      if (!next) {
        setReadError(UNREADABLE);
        return null;
      }
      setValue(next);
      setReadError('');
      return next;
    } catch (error) {
      if (!fence.isLatest(ticket)) return null;
      if (hasStatus(error, 401)) signin(errorText(error));
      else setReadError('Update settings could not be read. ' + errorText(error));
      return null;
    }
  }

  /**
   * `toast`: also say it in the status toast. Automatic installs are saved from a tile on the
   * page, where there is no room for a result line; the advanced sheet shows its own.
   */
  async function save(
    prompt: { why: string; verb: string },
    send: (password: string) => Promise<unknown>,
    done: (saved: UpdateSettings) => string,
    toast: boolean,
  ): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    const ticket = fence.take(); // any GET still in flight can no longer apply
    const setFeedback = (next: SettingsFeedback) => {
      setFeedbackState(next);
      if (toast) status(next.text, next.tone === 'error' ? 'error' : 'info');
    };
    setLocked(true);
    setFeedback({ text: 'Saving…', tone: undefined });
    try {
      const outcome = await withPassword(prompt, send);
      if (!outcome.ok) {
        if (outcome.retried) await read(true);
        setFeedback({ text: 'Cancelled. Nothing was changed.', tone: undefined });
        return;
      }
      const saved = parseSettings(outcome.value);
      // The POST reached root; an unreadable reply means re-read rather than guess.
      const current = saved ?? (await read(true));
      if (!saved) {
        setFeedback({
          text: current
            ? 'The Mirror accepted the request, but its reply could not be read. The settings shown are the ones now in force.'
            : 'The Mirror accepted the request, but the result could not be confirmed. Refresh before another change.',
          tone: 'error',
        });
        return;
      }
      if (!fence.isLatest(ticket)) return;
      setValue(saved);
      setReadError('');
      setFeedback({ text: done(saved), tone: 'info' });
    } catch (error) {
      if (hasStatus(error, 401)) {
        signin(errorText(error));
        return;
      }
      const refreshed = (await read(true)) !== null;
      const refused =
        refusalText(errorCode(error)) ??
        (hasStatus(error, 409) || hasStatus(error, 422)
          ? 'Not saved: the Mirror refused this change.'
          : null);
      setFeedback({
        text: refused ? refused + afterRefusal(refreshed) : errorText(error),
        tone: 'error',
      });
    } finally {
      busy.current = false;
      setLocked(false);
    }
  }

  function saveAutomatic(
    revision: number,
    components: Record<UpdateComponent, AutomaticComponent>,
  ): Promise<void> {
    return save(
      {
        why: 'Changes when the Mirror may install official updates by itself. Nothing installs now.',
        verb: 'Save automatic installs',
      },
      (password) =>
        api('/owner/updates/automatic', 'POST', automaticBody(password, revision, components)),
      automaticSaved,
      true,
    );
  }

  function saveDeveloper(
    revision: number,
    enabled: boolean,
    components: Record<UpdateComponent, Endpoint | null>,
  ): Promise<void> {
    return save(
      {
        why: enabled
          ? 'The Mirror will accept builds signed by this key from this server. Automatic installs for these parts turn off. Nothing installs now.'
          : 'Updates come from the official channel again. The installed build stays until you install another one.',
        verb: enabled ? 'Save developer channel' : 'Turn developer channel off',
      },
      (password) =>
        api(
          '/owner/updates/developer',
          'POST',
          developerBody(password, revision, enabled, components),
        ),
      developerSaved,
      false,
    );
  }

  useOnShow(() => void read());

  const readLatest = useLatest(read);
  useEffect(() => {
    if (refresh > 0) void readLatest.current();
  }, [refresh, readLatest]);

  return { value, readError, feedback, locked, read, saveAutomatic, saveDeveloper };
}
