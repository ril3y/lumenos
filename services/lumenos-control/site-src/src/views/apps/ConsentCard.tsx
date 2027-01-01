// What an installed app asks for, in plain words, with Allow / Not now. Shown for a new install
// and for an app the owner turned off (allowing again restores it). Sensitive items (full screen,
// camera, and exceptions that remove a sign on the Mirror) are each their own checkbox, off by
// default; allowing any of them asks for the Mirror password. Mount it keyed by consentKey(app), so a
// different proposal (another app, an update, new wording) never inherits earlier ticks.
import { useState } from 'react';
import {
  capabilitySentence,
  CONSENT_WORDING,
  consentItemSentence,
  TIER3_CAPABILITIES,
} from './messages';
import type { InstalledApp } from './types';

interface Props {
  app: InstalledApp;
  busy: boolean;
  onAllow: (approved: string[]) => void;
  onLater: () => void;
}

/** Identity of one consent proposal: selections belong to it alone. */
export function consentKey(app: InstalledApp): string {
  return [
    app.install,
    app.version,
    app.grant_revision,
    app.consent_wording ?? 'none',
    app.consent_items.join(','),
  ].join('|');
}

export function ConsentCard({ app, busy, onAllow, onLater }: Props) {
  const off = app.status === 'revoked';
  const [approved, setApproved] = useState<string[]>([]);
  // This page can only vouch for wording it renders: if the Mirror defines another version, offer none.
  const stale = app.consent_wording !== CONSENT_WORDING;
  const chosen = stale ? [] : approved;
  const basic = app.capabilities.filter((c) => !TIER3_CAPABILITIES.includes(c));
  const toggle = (item: string, on: boolean) =>
    setApproved((list) =>
      on ? [...list.filter((x) => x !== item), item] : list.filter((x) => x !== item),
    );
  const permissions = app.consent_items.filter((item) => !app.exceptions.includes(item));
  const exceptions = app.consent_items.filter((item) => app.exceptions.includes(item));
  const choices = (items: string[]) =>
    items.map((item) => (
      <label key={item} className="apps-ask-check">
        <input
          type="checkbox"
          checked={chosen.includes(item)}
          disabled={busy || stale}
          onChange={(event) => toggle(item, event.target.checked)}
        />
        <span>{consentItemSentence(item, app.title, app.limits)}</span>
      </label>
    ));
  return (
    <article className="tile apps-consent" aria-labelledby="apps-consent-title">
      <div className="apps-consent-main">
        <h3 id="apps-consent-title" className="apps-consent-title">
          {app.title} <span className="apps-by">by {app.publisher}</span> asks to:
        </h3>
        {off ? <p className="apps-consent-state">Turned off</p> : null}
        <ul className="apps-asks">
          {basic.map((capability) => (
            <li key={capability}>{capabilitySentence(capability, app.limits)}</li>
          ))}
        </ul>
        <p className="hint">
          {app.title} is an installed app, separate from LumenOS itself. It can do only what you
          allow here, and only when you press its buttons. You can turn it off any time.
        </p>
        <p className="apps-revision">
          Version {app.version} · permission set {app.grant_revision}
        </p>
      </div>
      <div className="apps-consent-side">
        {app.consent_items.length ? (
          <p className="hint">
            {stale
              ? 'This page is out of date for those permissions. Reload it to review them.'
              : 'Tick only what you want. Each choice needs your Mirror password.'}
          </p>
        ) : null}
        {permissions.length ? (
          <fieldset className="apps-asks-sensitive">
            <legend>Optional permissions</legend>
            {choices(permissions)}
          </fieldset>
        ) : null}
        {exceptions.length ? (
          <fieldset className="apps-asks-sensitive">
            <legend>Exceptions — these hide signs people nearby would normally see.</legend>
            {choices(exceptions)}
          </fieldset>
        ) : null}
        <div className="actions apps-consent-actions">
          <button type="button" className="primary" disabled={busy} onClick={() => onAllow(chosen)}>
            {off ? 'Allow again' : 'Allow'}
          </button>
          <button type="button" className="secondary" disabled={busy} onClick={onLater}>
            Not now
          </button>
        </div>
      </div>
    </article>
  );
}
