// Developer channel: one master switch and, per component, an optional build server. Saving
// changes where builds come from; it never installs one and never rolls anything back.
import { useState, type FormEvent } from 'react';
import { EndpointFields } from './EndpointFields';
import {
  COMPONENT_NAMES,
  COMPONENTS,
  draftFrom,
  draftProblems,
  endpointFrom,
  type Endpoint,
  type EndpointDraft,
  type UpdateComponent,
  type UpdateSettings,
} from './model';

interface Props {
  settings: UpdateSettings;
  locked: boolean;
  onSave: (
    revision: number,
    enabled: boolean,
    components: Record<UpdateComponent, Endpoint | null>,
  ) => void;
}

type Uses = Record<UpdateComponent, boolean>;
type Drafts = Record<UpdateComponent, EndpointDraft>;

const sameEndpoint = (a: Endpoint | null, b: Endpoint | null) =>
  JSON.stringify(a) === JSON.stringify(b);

export function DeveloperForm({ settings, locked, onSave }: Props) {
  const saved = settings.developer;
  const [enabled, setEnabled] = useState(saved.enabled);
  const [uses, setUses] = useState<Uses>({
    ui: saved.components.ui !== null,
    os: saved.components.os !== null,
  });
  const [drafts, setDrafts] = useState<Drafts>({
    ui: draftFrom(saved.components.ui),
    os: draftFrom(saved.components.os),
  });
  const [tried, setTried] = useState(false);

  // Turning the channel off always works: unfinished drafts are not checked and the saved
  // servers are kept unchanged for next time.
  const problems = {
    ui: enabled && uses.ui ? draftProblems(drafts.ui) : {},
    os: enabled && uses.os ? draftProblems(drafts.os) : {},
  };
  const invalid = COMPONENTS.some((c) => Object.keys(problems[c]).length > 0);
  const components: Record<UpdateComponent, Endpoint | null> = enabled
    ? {
        ui: uses.ui && !Object.keys(problems.ui).length ? endpointFrom(drafts.ui) : null,
        os: uses.os && !Object.keys(problems.os).length ? endpointFrom(drafts.os) : null,
      }
    : saved.components;
  const changed =
    enabled !== saved.enabled ||
    (enabled &&
      (COMPONENTS.some((c) => uses[c] !== (saved.components[c] !== null)) ||
        (!invalid && COMPONENTS.some((c) => !sameEndpoint(components[c], saved.components[c])))));
  const nothingSelected = enabled && !uses.ui && !uses.os;

  function submit(event: FormEvent) {
    event.preventDefault();
    setTried(true);
    if (invalid || nothingSelected) return;
    onSave(saved.revision, enabled, components);
  }

  return (
    <form className="stack" onSubmit={submit} aria-label="Developer channel" noValidate>
      <h3>Developer channel</h3>
      <p className="hint">
        Install test builds straight from your own build server instead of waiting for a public
        release. Builds must still be signed, by the key you enter here, and their version names
        include “dev”.
      </p>
      <label className="check">
        <input
          type="checkbox"
          checked={enabled}
          disabled={locked}
          onChange={(e) => setEnabled(e.currentTarget.checked)}
        />
        <span>
          <b>Use the developer channel</b>
          <small>
            Turning it off switches back to official updates. The build that is installed now stays
            until you install another one.
          </small>
        </span>
      </label>
      {COMPONENTS.map((c) => (
        <fieldset key={c} className="checks" disabled={!enabled}>
          <legend>{COMPONENT_NAMES[c]}</legend>
          <label className="check">
            <input
              type="checkbox"
              checked={uses[c]}
              disabled={locked || !enabled}
              onChange={(e) => {
                const on = e.currentTarget.checked;
                setUses((u) => ({ ...u, [c]: on }));
              }}
            />
            <span>
              <b>Take {COMPONENT_NAMES[c].toLowerCase()} builds from a build server</b>
              <small>Automatic installs for this part turn off when you save.</small>
            </span>
          </label>
          {uses[c] ? (
            <EndpointFields
              component={c}
              draft={drafts[c]}
              problems={tried ? problems[c] : {}}
              saved={settings.fingerprints[c]}
              locked={locked || !enabled}
              onChange={(patch) => setDrafts((d) => ({ ...d, [c]: { ...d[c], ...patch } }))}
            />
          ) : null}
        </fieldset>
      ))}
      {tried && nothingSelected ? (
        <p className="hint" data-tone="error">
          Choose at least one part to take from a build server, or turn the developer channel off.
        </p>
      ) : null}
      <div className="actions">
        <button className="primary" disabled={locked || !changed}>
          {enabled ? 'Save developer channel' : 'Save'}
        </button>
      </div>
    </form>
  );
}
