// State and server calls for the update settings panel. Read on show and after every save
// attempt; nothing polls. A save never starts an update, and every success message is built from
// the document root returned, not from what was sent.
import { useRef, useState } from 'react';
import { api, errorCode, errorText, hasStatus } from '../../../api/client';
import { useOnShow } from '../../../hooks/useOnShow';
import { usePassword } from '../../../hooks/usePassword';
import { useSession } from '../../../hooks/useSession';
import type { Tone } from '../../../status/StatusContext';
import {
  automaticBody,
  automaticSaved,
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

export function useUpdateSettings() {
  const { signin } = useSession();
  const { withPassword } = usePassword();
  const [value, setValue] = useState<UpdateSettings | null>(null);
  const [readError, setReadError] = useState('');
  const [feedback, setFeedback] = useState<SettingsFeedback>(NONE);
  const [locked, setLocked] = useState(false);
  const busy = useRef(false);

  /** Fresh settings from root; returns them, or null when they could not be read. */
  async function read(): Promise<UpdateSettings | null> {
    try {
      const next = parseSettings(await api(PATH));
      if (!next) {
        setReadError(UNREADABLE);
        return null;
      }
      setValue(next);
      setReadError('');
      return next;
    } catch (error) {
      if (hasStatus(error, 401)) signin(errorText(error));
      else setReadError('Update settings could not be read. ' + errorText(error));
      return null;
    }
  }

  async function save(
    prompt: { why: string; verb: string },
    send: (password: string) => Promise<unknown>,
    done: (saved: UpdateSettings) => string,
  ): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    setLocked(true);
    setFeedback({ text: 'Saving…', tone: undefined });
    try {
      const outcome = await withPassword(prompt, send);
      if (!outcome.ok) {
        if (outcome.retried) await read();
        setFeedback({ text: 'Cancelled. Nothing was changed.', tone: undefined });
        return;
      }
      const saved = parseSettings(outcome.value);
      // The POST reached root; an unreadable reply means re-read rather than guess.
      const current = saved ?? (await read());
      if (!saved) {
        setFeedback({
          text: current
            ? 'The Mirror accepted the request, but its reply could not be read. The settings shown are the ones now in force.'
            : 'The Mirror accepted the request, but the result could not be confirmed. Refresh before another change.',
          tone: 'error',
        });
        return;
      }
      setValue(saved);
      setReadError('');
      setFeedback({ text: done(saved), tone: 'info' });
    } catch (error) {
      if (hasStatus(error, 401)) {
        signin(errorText(error));
        return;
      }
      await read();
      setFeedback({
        text: hasStatus(error, 409) ? refusalText(errorCode(error)) : errorText(error),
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
    );
  }

  useOnShow(() => void read());

  return { value, readError, feedback, locked, read, saveAutomatic, saveDeveloper };
}
