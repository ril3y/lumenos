// Installed apps: status, version and publisher, with Open, Turn off and Remove.
import { Chip } from '../../components/Chip';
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
      <div className="apps-empty">
        <p>No apps installed yet.</p>
        <button type="button" className="primary" onClick={onStore}>
          Browse the store
        </button>
      </div>
    );
  return (
    <ul className="apps-list" aria-label="Installed apps">
      {installed.map((app) => (
        <li key={app.install} className="apps-row">
          <div className="apps-row-main">
            <p className="apps-name">{app.title}</p>
            <p className="apps-meta">
              Version {app.version} · by {app.publisher}
            </p>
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
  );
}
