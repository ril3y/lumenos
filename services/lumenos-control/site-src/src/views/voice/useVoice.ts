// State and server calls for the Voice view. Reads on show and on Refresh; one request at a time.
import { useRef, useState } from 'react';
import { api, errorText, hasStatus } from '../../api/client';
import { useOnShow } from '../../hooks/useOnShow';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { useLiveStatus } from '../../hooks/useLiveStatus';
import type { Tone } from '../../status/StatusContext';
import { confirmedVoiceText, voiceErrorMessage, voiceMayBeOn } from './messages';
import { isVoiceState, type VoiceSettings, type VoiceState } from './types';

export interface VoiceEnable {
  settings: VoiceSettings;
  /** A new bridge token; omitted keeps the stored one. */
  token?: string;
  clear_token?: boolean;
}

const CANCELLED = Symbol('cancelled');
const CANCELLED_RETRIED = Symbol('cancelled-after-refused-password');

export interface VoiceResult {
  text: string;
  tone: Tone | undefined;
}

export function useVoice() {
  const { signin } = useSession();
  const { withPassword } = usePassword();
  const [value, setValue] = useState<VoiceState | null>(null);
  const [generation, setGeneration] = useState(0);
  const [locked, setLocked] = useState(false);
  const [refreshLocked, setRefreshLocked] = useState(false);
  const [unchecked, setUnchecked] = useState(true);
  const [result, setResult] = useState<VoiceResult>({ text: '', tone: undefined });
  const busy = useRef(false);
  const current = useRef<VoiceState | null>(null);

  const live = useLiveStatus<VoiceState>({
    path: '/owner/voice',
    accept: isVoiceState,
    canRead: () => !busy.current,
    apply: (next) => {
      const previous = current.current;
      if (
        previous &&
        (previous.state !== next.state ||
          previous.enabled !== next.enabled ||
          JSON.stringify(previous.runtime_check) !== JSON.stringify(next.runtime_check))
      ) {
        setResult({ text: '', tone: undefined });
      }
      current.current = next;
      setValue(next);
      setUnchecked(false);
      setLocked(false);
    },
    fail: (error) => {
      setUnchecked(true);
      setLocked(true);
      if (hasStatus(error, 401)) signin(errorText(error));
      else report(voiceErrorMessage(error), true);
    },
  });

  function report(text: string, bad = false): void {
    const tone: Tone = bad ? 'error' : 'info';
    setResult({ text, tone });
    // Voice owns an inline live result. Do not duplicate it in the shared toast,
    // or clear another action's sticky error/retry there.
  }

  function render(next: VoiceState): void {
    current.current = next;
    setValue(next);
    setGeneration((g) => g + 1);
    setLocked(false);
    setUnchecked(false);
  }

  async function read(): Promise<boolean> {
    if (busy.current) return false;
    busy.current = true;
    live.cancel();
    setLocked(true);
    setRefreshLocked(true);
    try {
      const next = await api<unknown>('/owner/voice');
      if (!isVoiceState(next)) throw new Error('The voice status reply was incomplete.');
      render(next);
      setResult({ text: '', tone: undefined });
      return true;
    } catch (error) {
      setUnchecked(true);
      if (hasStatus(error, 401)) signin(errorText(error));
      else report(voiceErrorMessage(error), true);
      return false;
    } finally {
      busy.current = false;
      setRefreshLocked(false);
    }
  }

  async function send(
    run: () => Promise<unknown>,
    done: string | ((value: VoiceState) => string),
  ): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    live.cancel();
    setLocked(true);
    setRefreshLocked(true);
    let reply: unknown;
    let error: unknown;
    try {
      reply = await run();
    } catch (caught) {
      error = caught;
      const code = (caught as { code?: string }).code;
      if (hasStatus(caught, 401) && code !== 'login_failed') signin(errorText(caught));
    } finally {
      busy.current = false;
      setRefreshLocked(false);
    }
    if (reply === CANCELLED) {
      setLocked(false);
      report('Cancelled. Nothing was changed.');
      return;
    }
    if (reply === CANCELLED_RETRIED) {
      if (await read()) report('Cancelled. Nothing was changed.');
      return;
    }
    let checked = true;
    if (isVoiceState(reply)) render(reply);
    else checked = await read();
    if (!checked) {
      report(
        (error ? voiceErrorMessage(error) : 'Request returned.') +
          ' Status could not be confirmed. Refresh before another change.',
        true,
      );
      return;
    }
    if ((error as { code?: string } | undefined)?.code === 'service_runtime_check_failed') {
      report(''); // the persistent runtime card is the one explanation and recovery path
    } else
      report(
        error
          ? voiceErrorMessage(error)
          : typeof done === 'function'
            ? done(current.current!)
            : done,
        !!error,
      );
  }

  async function enable(body: VoiceEnable): Promise<void> {
    const on = value ? voiceMayBeOn(value) : false;
    await send(
      async () => {
        const outcome = await withPassword(
          {
            why: on
              ? 'Saves the Hey Lumen settings and restarts the wake word service.'
              : 'After “Hey Lumen”, the Mirror records your request and sends it to the agent address you entered.',
            verb: on ? 'Save and restart' : 'Turn on Hey Lumen',
          },
          (password) => api('/owner/voice/enable', 'POST', { ...body, password }),
        );
        return outcome.ok ? outcome.value : outcome.retried ? CANCELLED_RETRIED : CANCELLED;
      },
      (next) => (on ? 'Hey Lumen settings saved. ' : '') + confirmedVoiceText(next),
    );
  }

  async function disable(): Promise<void> {
    await send(() => api('/owner/voice/disable', 'POST', {}), 'Hey Lumen is off.');
  }

  useOnShow(() => void read());

  return { value, generation, locked, refreshLocked, unchecked, result, read, enable, disable };
}
