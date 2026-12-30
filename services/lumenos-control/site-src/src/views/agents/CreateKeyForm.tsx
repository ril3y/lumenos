// "Add an agent key": name, optional expiry and permissions; the password is asked in the
// shared dialog. On success the one-time key is revealed and the key list re-read.
import type { FormEvent } from 'react';
import { api } from '../../api/client';
import type { Scope } from '../../api/types';
import { useAction } from '../../hooks/useAction';
import { usePassword } from '../../hooks/usePassword';
import { useSession } from '../../hooks/useSession';
import { createReason } from './scopes';
import { Icon } from '../../components/Icon';

interface Props {
  /** Clears any key still on screen before a new one is made. */
  onBeforeCreate: () => void;
  onCreated: (key: string) => void;
}

interface CreatedKey {
  key: string;
}

export function CreateKeyForm({ onBeforeCreate, onCreated }: Props) {
  const { busy, run } = useAction();
  const { withPassword } = usePassword();
  const { refresh } = useSession();

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const fields = event.currentTarget.elements;
    const value = (name: string) => (fields.namedItem(name) as HTMLInputElement).value;
    const checked = (name: string) => (fields.namedItem(name) as HTMLInputElement).checked;

    void run(async () => {
      onBeforeCreate();
      const name = value('name');
      const scopes: Scope[] = [];
      if (checked('display')) scopes.push('cards:write');
      if (checked('state')) scopes.push('state:read');
      const days = value('days');
      const expires_at = days ? Date.now() / 1000 + Number(days) * 86400 : null;
      const outcome = await withPassword(
        { why: createReason(name, scopes), verb: 'Create key' },
        (password) =>
          api<CreatedKey>('/owner/keys', 'POST', { name, scopes, expires_at, password }),
      );
      if (!outcome.ok) return false;
      onCreated(outcome.value.key);
      await refresh();
    }, 'Key created.');
  };

  return (
    <form id="create" className="agents-create" onSubmit={onSubmit}>
      <section className="tile agents-form" aria-labelledby="agents-add-title">
        <h3 id="agents-add-title" className="tile-title">
          add a key
        </h3>
        <div className="agents-fields">
          <label className="field">
            Key name
            <input name="name" maxLength={64} required placeholder="e.g. Hermes on zeus" />
          </label>
          <label className="field">
            Expiry days
            <input name="days" type="number" min="1" max="366" placeholder="Never" />
            <small className="hint">Leave blank for no expiry.</small>
          </label>
        </div>
        <fieldset className="checks">
          <legend>Permissions</legend>
          <label className="check">
            <input type="checkbox" name="display" defaultChecked />
            <span>
              <b>Show cards and notifications</b>
              <small>Draws typed cards on the Mirror. It cannot run code or change settings.</small>
            </span>
          </label>
          <label className="check">
            <input type="checkbox" name="state" defaultChecked />
            <span>
              <b>Read display capabilities</b>
              <small>
                What the Mirror can show and whether its display software is reporting. No camera or
                microphone.
              </small>
            </span>
          </label>
        </fieldset>
      </section>
      <button className="tile tile-action agents-submit" disabled={busy} aria-label="Create key">
        <Icon name="key" />
        <span className="tile-title">Create key</span>
        <span className="tile-hint">Asks for the Mirror password</span>
      </button>
    </form>
  );
}
