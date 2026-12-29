// State and server calls for the Apps view. Reads on show, after every change and on Check store;
// polls every 3 s only while this view is shown and an app is playing. One change at a time.
import { useRef, useState } from 'react';
import { api, errorText, hasStatus } from '../../api/client';
import { useOnShow } from '../../hooks/useOnShow';
import { useSession } from '../../hooks/useSession';
import { usePassword } from '../../hooks/usePassword';
import type { Tone } from '../../status/StatusContext';
import { appsErrorMessage, CONSENT_WORDING } from './messages';
import { usePollWhile } from './usePollWhile';
import { installedOf, isAppsReply, type AppVerb, type AppsReply, type InstalledApp } from './types';

export interface AppsResult {
  text: string;
  tone: Tone | undefined;
}

const INCOMPLETE = 'The Mirror’s reply was incomplete. Refresh to check the current state.';

function appPath(install: string, rest = ''): string {
  return '/owner/apps/' + encodeURIComponent(install) + rest;
}

export function useApps() {
  const { signin } = useSession();
  const { withPassword } = usePassword();
  const [reply, setReply] = useState<AppsReply | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AppsResult>({ text: '', tone: undefined });
  const busyRef = useRef(false);
  /** Bumped by every read and change, so an older poll reply never overwrites newer state. */
  const generation = useRef(0);

  function fail(error: unknown): void {
    if (hasStatus(error, 401)) signin(errorText(error));
    else setResult({ text: appsErrorMessage(error), tone: 'error' });
  }

  function merge(app: InstalledApp): void {
    setReply((current) =>
      current
        ? {
            ...current,
            installed: current.installed.map((item) => (item.install === app.install ? app : item)),
          }
        : current,
    );
  }

  async function load(path: string, method: 'GET' | 'POST'): Promise<boolean> {
    ++generation.current;
    const value = await api<unknown>(path, method, method === 'POST' ? {} : undefined);
    if (!isAppsReply(value)) throw new Error(INCOMPLETE);
    setReply(value);
    return true;
  }

  /** Run one request with the view locked; `done` is the result line on success. */
  async function run(fn: () => Promise<unknown>, done: string): Promise<boolean> {
    if (busyRef.current) return false;
    busyRef.current = true;
    setBusy(true);
    setResult({ text: 'Working…', tone: 'info' });
    let ok = false;
    try {
      await fn();
      setResult({ text: done, tone: 'info' });
      ok = true;
    } catch (error) {
      fail(error);
      // Show what the Mirror actually has after a refusal (e.g. something else playing).
      if (!hasStatus(error, 401)) await load('/owner/apps', 'GET').catch(() => undefined);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
    return ok;
  }

  async function read(): Promise<boolean> {
    return run(() => load('/owner/apps', 'GET'), '');
  }

  async function checkStore(): Promise<boolean> {
    return run(() => load('/owner/apps/store/refresh', 'POST'), 'Store checked.');
  }

  async function changeApp(
    path: string,
    method: 'POST' | 'DELETE',
    body: unknown,
  ): Promise<InstalledApp> {
    ++generation.current;
    const app = installedOf(await api<unknown>(path, method, body));
    if (!app) throw new Error(INCOMPLETE);
    merge(app);
    return app;
  }

  /** Install from the store; resolves with the new install id (for its consent screen). */
  async function install(id: string, title: string): Promise<string | null> {
    let installed: string | null = null;
    await run(async () => {
      ++generation.current;
      const app = installedOf(await api<unknown>('/owner/apps/store/install', 'POST', { id }));
      if (!app) throw new Error(INCOMPLETE);
      installed = app.install;
      await load('/owner/apps', 'GET');
    }, title + ' is installed. Review what it asks before it can do anything.');
    return installed;
  }

  async function consent(app: InstalledApp, approved: string[] = []): Promise<boolean> {
    // Keep only items the app really asks for, in the server's order (dependency closure is checked there).
    const items = app.consent_items.filter((item) => approved.includes(item));
    if (!items.length) {
      return run(
        () =>
          changeApp(appPath(app.install, '/consent'), 'POST', {
            grant_revision: app.grant_revision,
          }),
        app.title + ' is on.',
      );
    }
    let cancelled = false;
    const ok = await run(async () => {
      const outcome = await withPassword(
        {
          why: 'Allowing ' + app.title + ' these permissions needs your Mirror password.',
          verb: 'Allow',
        },
        (password) =>
          changeApp(appPath(app.install, '/consent'), 'POST', {
            grant_revision: app.grant_revision,
            approved: items,
            password,
            wording: CONSENT_WORDING,
          }),
      );
      if (!outcome.ok) cancelled = true;
    }, app.title + ' is on.');
    if (cancelled) setResult({ text: 'Nothing was changed.', tone: 'info' });
    return ok && !cancelled;
  }

  async function revoke(app: InstalledApp): Promise<boolean> {
    return run(
      () => changeApp(appPath(app.install, '/revoke'), 'POST', {}),
      app.title + ' is turned off.',
    );
  }

  async function remove(app: InstalledApp): Promise<boolean> {
    return run(async () => {
      ++generation.current;
      await api<unknown>(appPath(app.install), 'DELETE');
      await load('/owner/apps', 'GET');
    }, app.title + ' is removed.');
  }

  async function act(
    app: InstalledApp,
    verb: AppVerb,
    args: Record<string, unknown>,
    done: string,
  ): Promise<boolean> {
    return run(() => changeApp(appPath(app.install, '/actions'), 'POST', { verb, args }), done);
  }

  async function poll(): Promise<void> {
    if (busyRef.current) return;
    const started = ++generation.current;
    try {
      const value = await api<unknown>('/owner/apps', 'GET', undefined, { passive: true });
      if (started === generation.current && !busyRef.current && isAppsReply(value)) setReply(value);
    } catch (error) {
      if (hasStatus(error, 401)) signin(errorText(error));
    }
  }

  const playing = !!reply?.installed.some((app) => app.playing);
  usePollWhile(playing, poll, 3000);
  useOnShow(() => void read());

  /** Moving to another Apps tab drops the previous result line (it was about that tab). */
  function clearResult(): void {
    if (!busyRef.current) setResult({ text: '', tone: undefined });
  }

  return {
    reply,
    busy,
    result,
    clearResult,
    read,
    checkStore,
    install,
    consent,
    revoke,
    remove,
    act,
  };
}
