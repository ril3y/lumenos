// The operating system tile while the Mirror restarts for an update: what is happening, how long
// it usually takes, a moving bar and the time so far. Requests fail while the Mirror is away and
// that is expected, so nothing here looks like an error until it has been away far too long. The
// change itself is announced once by the site's status line (useFlight); this tile is not a live
// region, so the ticking time is never read out.
import { useEffect, useState } from 'react';
import { elapsedText, waitText, type FlightView } from './restart';

type Waiting = Extract<FlightView, { kind: 'restarting' | 'finishing' | 'overdue' }>;

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <span className="upd-restart-time">{elapsedText(now - since)}</span>;
}

export function RestartTile({ view }: { view: Waiting }) {
  const words = waitText(view);
  if (!words) return null;
  const label =
    view.kind === 'finishing'
      ? view.unread
        ? 'Waiting for the update result'
        : 'Checking the new version'
      : view.kind === 'overdue'
        ? 'Still waiting for the Mirror'
        : 'Restarting';
  return (
    <div className="upd-part" data-component="os">
      <section
        className="tile upd-tile upd-tile-os upd-restart"
        aria-labelledby="upd-os-title"
        data-flight={view.kind}
        data-tone={words.tone}
      >
        <h3 id="upd-os-title" className="tile-title">
          operating system
        </h3>
        {view.to ? (
          <p className="upd-restart-versions">
            {view.from ? <span>{view.from}</span> : null}
            {view.from ? <span aria-hidden="true"> → </span> : null}
            {view.from ? <span className="visually-hidden"> to </span> : null}
            <span className="upd-restart-to">{view.to}</span>
          </p>
        ) : null}
        <p className="upd-restart-headline">{words.headline}</p>
        <p className="upd-meta">{words.detail}</p>
        <div className="upd-progress upd-restart-progress">
          <p className="upd-progress-label">
            <span>{label + '…'}</span>
            <Elapsed since={view.since} />
          </p>
          <progress aria-label={label} />
        </div>
      </section>
    </div>
  );
}
