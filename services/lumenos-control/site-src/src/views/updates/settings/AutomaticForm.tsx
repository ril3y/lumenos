// Automatic installs: one switch and one time window per component, both Off unless root says
// otherwise. A component on the developer channel is manual-only, so its switch is disabled.
import { useState, type FormEvent } from 'react';
import {
  COMPONENT_NAMES,
  COMPONENTS,
  developerSelected,
  hoursProblem,
  type AutomaticComponent,
  type UpdateComponent,
  type UpdateSettings,
} from './model';

interface Props {
  settings: UpdateSettings;
  locked: boolean;
  onSave: (revision: number, components: Record<UpdateComponent, AutomaticComponent>) => void;
}

export function AutomaticForm({ settings, locked, onSave }: Props) {
  const [draft, setDraft] = useState(settings.automatic.components);
  const problems = {
    ui: hoursProblem(draft.ui.install_hours),
    os: hoursProblem(draft.os.install_hours),
  };
  const changed = COMPONENTS.some(
    (c) =>
      draft[c].auto_install !== settings.automatic.components[c].auto_install ||
      draft[c].install_hours !== settings.automatic.components[c].install_hours,
  );

  function set(c: UpdateComponent, patch: Partial<AutomaticComponent>) {
    setDraft((d) => ({ ...d, [c]: { ...d[c], ...patch } }));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (problems.ui || problems.os) return;
    // A developer-selected part is manual-only: never ask root to auto-install it.
    const manualOff = (c: UpdateComponent) =>
      developerSelected(settings, c) ? { ...draft[c], auto_install: false } : draft[c];
    onSave(settings.automatic.revision, { ui: manualOff('ui'), os: manualOff('os') });
  }

  return (
    <form className="stack" onSubmit={submit} aria-label="Automatic installs">
      <h3>Automatic installs</h3>
      <p className="hint">
        Off means updates still show here and install only when you choose Install.
      </p>
      {COMPONENTS.map((c) => {
        const manual = developerSelected(settings, c);
        const id = `auto-hours-${c}`;
        return (
          <fieldset key={c} className="checks upd-auto">
            <legend>{COMPONENT_NAMES[c]}</legend>
            <label className="check">
              <input
                type="checkbox"
                checked={!manual && draft[c].auto_install}
                disabled={locked || manual}
                onChange={(e) => set(c, { auto_install: e.currentTarget.checked })}
              />
              <span>
                <b>Install official updates automatically</b>
                <small>
                  {manual
                    ? 'Not available while this part uses the developer channel: developer builds install only when you choose Install.'
                    : 'The Mirror installs a signed update during the hours below and restarts if it needs to.'}
                </small>
              </span>
            </label>
            <label className="field" htmlFor={id}>
              Install hours
              <input
                id={id}
                name={id}
                inputMode="numeric"
                autoComplete="off"
                spellCheck={false}
                maxLength={5}
                placeholder="Any time"
                value={draft[c].install_hours}
                disabled={locked || manual || !draft[c].auto_install}
                aria-invalid={problems[c] ? true : undefined}
                aria-describedby={`${id}-hint`}
                onChange={(e) => set(c, { install_hours: e.currentTarget.value.trim() })}
              />
              <small
                id={`${id}-hint`}
                className="hint"
                data-tone={problems[c] ? 'error' : undefined}
              >
                {problems[c] ||
                  'Mirror time, start hour to end hour, like 02-05. Empty means any time.'}
              </small>
            </label>
          </fieldset>
        );
      })}
      <div className="actions">
        <button className="primary" disabled={locked || !changed || !!problems.ui || !!problems.os}>
          Save automatic installs
        </button>
      </div>
    </form>
  );
}
