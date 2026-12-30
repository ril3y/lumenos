// "Add a key": paste one public key; the password is asked in the shared dialog.
import { useState, type FormEvent } from 'react';
import { keyName } from './messages';

interface Props {
  busy: boolean;
  full: boolean;
  onAdd: (key: string, name: string) => Promise<boolean>;
}

/** The comment of a pasted key line, for the confirmation text. */
function pastedName(text: string): string {
  const fields = text.trim().split(/\s+/);
  return keyName({ comment: fields.slice(2).join(' '), label: fields[0] || 'This' });
}

export function AddKeyForm({ busy, full, onAdd }: Props) {
  const [text, setText] = useState('');

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const key = text.trim();
    if (!key) return;
    void onAdd(key, pastedName(key)).then((added) => {
      if (added) setText('');
    });
  };

  return (
    <form className="ssh-add-form" onSubmit={onSubmit}>
      <label className="field">
        Public key
        <textarea
          name="key"
          rows={3}
          spellCheck={false}
          autoComplete="off"
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder="ssh-ed25519 AAAA… you@computer"
        />
        <small className="hint">
          Paste the .pub file, e.g. the output of <code>cat ~/.ssh/id_ed25519.pub</code>. No key
          yet? Run <code>ssh-keygen -t ed25519</code> on your computer. Never paste the private key.
        </small>
      </label>
      <div className="ssh-add-actions">
        <button className="primary" disabled={busy || full || !text.trim()}>
          Add key
        </button>
      </div>
      {full && <p className="hint">The Mirror has the most keys it allows. Remove one first.</p>}
    </form>
  );
}
