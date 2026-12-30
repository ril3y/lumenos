// The store: apps from the signed store index, with Install and Check store.
import { Chip } from '../../components/Chip';
import { capabilityChip, checkedText, storeErrorText } from './messages';
import type { StoreState } from './types';

interface Props {
  store: StoreState;
  busy: boolean;
  onCheck: () => void;
  onInstall: (id: string, title: string) => void;
  onOpen: (id: string) => void;
}

export function StorePanel({ store, busy, onCheck, onInstall, onOpen }: Props) {
  return (
    <section className="tile apps-tile apps-store" aria-labelledby="apps-store-title">
      <div className="apps-tile-head">
        <h3 id="apps-store-title" className="tile-title">
          store
        </h3>
        <p className="apps-checked">{checkedText(store.checked_utc)}</p>
        <button type="button" className="apps-head-button" disabled={busy} onClick={onCheck}>
          Check store
        </button>
      </div>
      {store.error ? (
        <p className="apps-warning" role="alert">
          {storeErrorText(store.error)}
        </p>
      ) : null}
      {store.apps.length ? (
        <ul className="apps-list tile-scroll" aria-label="Store apps">
          {store.apps.map((app) => (
            <li key={app.id} className="apps-row">
              <div className="apps-row-main">
                <p className="apps-name">{app.title}</p>
                <p className="apps-summary">{app.summary}</p>
                <p className="apps-meta">
                  Version {app.version} · by {app.publisher}
                </p>
                <ul className="chips" aria-label={'What ' + app.title + ' can ask for'}>
                  {app.capabilities.map((capability) => (
                    <li key={capability}>
                      <Chip state="off">{capabilityChip(capability)}</Chip>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="actions apps-row-actions">
                {app.installed ? (
                  <button
                    type="button"
                    className="secondary"
                    aria-label={'Open ' + app.title}
                    onClick={() => onOpen(app.id)}
                  >
                    Installed · Open
                  </button>
                ) : (
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    aria-label={'Install ' + app.title}
                    onClick={() => onInstall(app.id, app.title)}
                  >
                    Install
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="apps-empty">
          {store.checked_utc
            ? 'The store has no apps for this Mirror.'
            : 'Check the store to see its apps.'}
        </p>
      )}
    </section>
  );
}
