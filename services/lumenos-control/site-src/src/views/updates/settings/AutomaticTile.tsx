// Automatic installs: one switch per part and the install hours, both Off unless root says
// otherwise. Each change is saved on its own, with the Mirror password, and the tile always shows
// what root has in force (a cancelled prompt leaves the switch where it was). A part on the
// developer channel is manual-only, so its switch is disabled.
import { useState } from 'react';
import { Icon } from '../../../components/Icon';
import { HoursSheet, type HoursTarget } from './HoursSheet';
import {
  COMPONENT_NAMES as LABELS,
  COMPONENTS,
  developerSelected,
  hoursText,
  type AutomaticComponent,
  type UpdateComponent,
  type UpdateSettings,
} from './model';

interface Props {
  settings: UpdateSettings;
  locked: boolean;
  onSave: (revision: number, components: Record<UpdateComponent, AutomaticComponent>) => void;
}

export function AutomaticTile({ settings, locked, onSave }: Props) {
  const [editing, setEditing] = useState<HoursTarget | null>(null);
  const current = settings.automatic.components;
  const shared = current.ui.install_hours === current.os.install_hours;

  /** Save what is in force with one part changed. A developer-selected part never auto-installs. */
  function save(patch: Partial<Record<UpdateComponent, Partial<AutomaticComponent>>>) {
    const next = (c: UpdateComponent): AutomaticComponent => {
      const merged = { ...current[c], ...patch[c] };
      return developerSelected(settings, c) ? { ...merged, auto_install: false } : merged;
    };
    onSave(settings.automatic.revision, { ui: next('ui'), os: next('os') });
  }

  const hoursRows: { target: HoursTarget; label: string; hours: string }[] = shared
    ? [{ target: 'both', label: 'Install hours', hours: current.ui.install_hours }]
    : COMPONENTS.map((c) => ({
        target: c,
        label: LABELS[c] + ' hours',
        hours: current[c].install_hours,
      }));

  return (
    <section className="tile upd-auto" aria-labelledby="upd-auto-title">
      <h3 id="upd-auto-title" className="tile-title">
        automatic installs
      </h3>
      <div className="upd-rows">
        {COMPONENTS.map((c) => {
          const manual = developerSelected(settings, c);
          const on = !manual && current[c].auto_install;
          return (
            <div key={c} className="upd-row">
              <span className="upd-row-label">
                {LABELS[c]}
                {manual ? <small>Developer builds install only by hand</small> : null}
              </span>
              <label className="upd-switch">
                <span aria-hidden="true">{on ? 'On' : 'Off'}</span>
                <input
                  type="checkbox"
                  role="switch"
                  aria-label={'Install ' + LABELS[c].toLowerCase() + ' automatically'}
                  checked={on}
                  disabled={locked || manual}
                  onChange={(e) => save({ [c]: { auto_install: e.currentTarget.checked } })}
                />
              </label>
            </div>
          );
        })}
        {hoursRows.map((row) => (
          <button
            key={row.target}
            type="button"
            className="upd-row upd-row-button"
            disabled={locked}
            onClick={() => setEditing(row.target)}
          >
            <span className="upd-row-label">{row.label}</span>
            <span className="upd-row-value">
              {hoursText(row.hours)}
              <Icon name="next" />
            </span>
          </button>
        ))}
      </div>
      <HoursSheet
        target={editing}
        settings={settings}
        locked={locked}
        onClose={() => setEditing(null)}
        onSave={(patch) => save(patch)}
      />
    </section>
  );
}
