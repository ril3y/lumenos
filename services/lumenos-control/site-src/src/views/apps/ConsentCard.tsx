// What an installed app asks for, in plain words, with Allow / Not now. Shown for a new install
// and for an app the owner turned off (allowing again restores it).
import { capabilitySentence } from './messages';
import type { InstalledApp } from './types';

interface Props {
  app: InstalledApp;
  busy: boolean;
  onAllow: () => void;
  onLater: () => void;
}

export function ConsentCard({ app, busy, onAllow, onLater }: Props) {
  const off = app.status === 'revoked';
  return (
    <article className="apps-consent" aria-labelledby="apps-consent-title">
      {off ? <p className="apps-consent-kicker">Turned off</p> : null}
      <h2 id="apps-consent-title" className="apps-consent-title">
        {app.title} <span className="apps-by">by {app.publisher}</span> asks to:
      </h2>
      <ul className="apps-asks">
        {app.capabilities.map((capability) => (
          <li key={capability}>{capabilitySentence(capability, app.limits)}</li>
        ))}
      </ul>
      <p className="hint">
        {app.title} is an installed app, separate from LumenOS itself. It can do only what is listed
        here, and only when you press its buttons. You can turn it off any time.
      </p>
      <div className="actions">
        <button type="button" className="primary" disabled={busy} onClick={onAllow}>
          {off ? 'Allow again' : 'Allow'}
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={onLater}>
          Not now
        </button>
      </div>
      <p className="apps-revision">
        Version {app.version} · permission set {app.grant_revision}
      </p>
    </article>
  );
}
