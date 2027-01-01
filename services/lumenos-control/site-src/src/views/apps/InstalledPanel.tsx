// Installed apps: status, version and publisher, with Open, Turn off and Remove.
import { Chip } from '../../components/Chip';
import { ActionTile } from '../../components/Tile';
import { ConfirmButton } from '../../components/ConfirmButton';
import { STATUS_CHIP, STATUS_TEXT } from './messages';
import type { InstalledApp } from './types';

interface Props {
  installed: readonly InstalledApp[];
  busy: boolean;
  onOpen: (install: string) => void;
  onRevoke: (app: InstalledApp) => void;
  onRemove: (app: InstalledApp) => void;
  onStore: () => void;
}

export function InstalledPanel({ installed, busy, onOpen, onRevoke, onRemove, onStore }: Props) {
  if (!installed.length)
    return (
      <div className="apps-empty-grid">
        <section className="tile apps-tile apps-empty" aria-labelledby="apps-installed-title">
          <h3 id="apps-installed-title" className="tile-title">
            installed
          </h3>
          <p>No apps installed yet.</p>
        </section>
        <ActionTile title="Browse the store" icon="apps" onClick={onStore} />
      </div>
    );
  return (
    <section className="tile apps-tile apps-installed" aria-labelledby="apps-installed-title">
      <div className="apps-tile-head">
        <h3 id="apps-installed-title" className="tile-title">
          installed
        </h3>
      </div>
      <ul className="apps-list tile-scroll" aria-label="Installed apps">
        {installed.map((app) => (
          <li key={app.install} className="apps-row">
            <div className="apps-row-main">
              <p className="apps-name">{app.title}</p>
              <p className="apps-meta">
                Version {app.version} · by {app.publisher}
              </p>
              {app.granted?.exceptions.includes('stage-without-card') ? (
                <p className="apps-meta">Full-screen videos can hide the playing label.</p>
              ) : null}
              {app.granted?.exceptions.includes('sound-without-card') ? (
                <p className="apps-meta">Sounds can play without a card.</p>
              ) : null}
              <div className="chips">
                <Chip state={STATUS_CHIP[app.status]}>{STATUS_TEXT[app.status]}</Chip>
                {app.playing ? <Chip state="on">Playing now</Chip> : null}
              </div>
            </div>
            <div className="actions apps-row-actions">
              <button
                type="button"
                className={app.status === 'pending_consent' ? 'primary' : 'secondary'}
                aria-label={(app.status === 'pending_consent' ? 'Review ' : 'Open ') + app.title}
                onClick={() => onOpen(app.install)}
              >
                {app.status === 'pending_consent' ? 'Review' : 'Open'}
              </button>
              {app.status === 'granted' ? (
                <ConfirmButton
                  label="Turn off"
                  sure="Confirm turn off"
                  ariaLabel={'Turn off ' + app.title}
                  disabled={busy}
                  onConfirm={() => onRevoke(app)}
                />
              ) : null}
              <ConfirmButton
                label="Remove"
                sure="Confirm remove"
                ariaLabel={'Remove ' + app.title}
                disabled={busy}
                onConfirm={() => onRemove(app)}
              />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
