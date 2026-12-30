// The small editor behind an "Install hours" row. One shared window sets both parts; when the
// parts already differ, each row edits its own. Saving asks for the Mirror password; a saved
// change re-mounts the tile, which closes this sheet.
import { useState, type FormEvent } from 'react';
import { Sheet } from '../../../components/Sheet';
import {
  hoursProblem,
  type AutomaticComponent,
  type UpdateComponent,
  type UpdateSettings,
} from './model';

export type HoursTarget = UpdateComponent | 'both';

const TITLES: Readonly<Record<HoursTarget, string>> = {
  both: 'install hours',
  ui: 'mirror software hours',
  os: 'operating system hours',
};

interface Props {
  target: HoursTarget | null;
  settings: UpdateSettings;
  locked: boolean;
  onClose: () => void;
  onSave: (patch: Partial<Record<UpdateComponent, Partial<AutomaticComponent>>>) => void;
}

export function HoursSheet({ target, settings, locked, onClose, onSave }: Props) {
  return (
    <Sheet open={target !== null} title={TITLES[target ?? 'both']} onClose={onClose}>
      {target ? (
        <HoursForm target={target} settings={settings} locked={locked} onSave={onSave} />
      ) : null}
    </Sheet>
  );
}

function HoursForm({
  target,
  settings,
  locked,
  onSave,
}: {
  target: HoursTarget;
  settings: UpdateSettings;
  locked: boolean;
  onSave: Props['onSave'];
}) {
  const saved = settings.automatic.components[target === 'both' ? 'ui' : target].install_hours;
  const [hours, setHours] = useState(saved);
  const problem = hoursProblem(hours);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (problem) return;
    const patch = { install_hours: hours };
    onSave(target === 'both' ? { ui: patch, os: patch } : { [target]: patch });
  }

  return (
    <form className="stack upd-hours" onSubmit={submit} aria-label="Install hours">
      <div className="field">
        <label htmlFor="upd-hours">Hours</label>
        <input
          id="upd-hours"
          name="upd-hours"
          inputMode="numeric"
          autoComplete="off"
          spellCheck={false}
          maxLength={5}
          placeholder="Any time"
          value={hours}
          disabled={locked}
          aria-invalid={problem ? true : undefined}
          aria-describedby="upd-hours-hint"
          onChange={(e) => setHours(e.currentTarget.value.trim())}
        />
        <small id="upd-hours-hint" className="hint" data-tone={problem ? 'error' : undefined}>
          {problem || 'Mirror time, start hour to end hour, like 02-05. Empty means any time.'}
        </small>
      </div>
      <p className="hint">
        {target === 'both'
          ? 'Used by both parts when their automatic installs are on. '
          : 'Used when this part’s automatic installs are on. '}
        Nothing installs now.
      </p>
      <div className="actions">
        <button className="primary" disabled={locked || !!problem || hours === saved}>
          Save install hours
        </button>
      </div>
    </form>
  );
}
