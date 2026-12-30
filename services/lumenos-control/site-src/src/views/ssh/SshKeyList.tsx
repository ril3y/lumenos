// The keys that can log in, each with its fingerprint and a Remove button.
import { keyName } from './messages';
import type { SshKey } from './types';

interface Props {
  keys: readonly SshKey[];
  otherLines: number;
  busy: boolean;
  onRemove: (key: SshKey, last: boolean) => void;
}

export function SshKeyList({ keys, otherLines, busy, onRemove }: Props) {
  const last = keys.length === 1;
  return (
    <>
      <ul className="ssh-key-list" aria-label="Keys that can log in">
        {keys.map((key) => (
          <li key={key.fingerprint}>
            <div>
              <p className="ssh-key-name">{keyName(key)}</p>
              <p className="ssh-key-meta">
                {key.label} · {key.bits} bits
              </p>
              <p className="fingerprint">{key.fingerprint}</p>
            </div>
            <div className="ssh-key-actions">
              <button
                type="button"
                className="danger"
                aria-label={'Remove ' + keyName(key)}
                disabled={busy}
                onClick={() => onRemove(key, last)}
              >
                Remove
              </button>
            </div>
          </li>
        ))}
      </ul>
      {keys.length === 0 && (
        <p className="ssh-empty">
          {otherLines > 0
            ? 'No key was added here. Add one below to use SSH.'
            : 'No key can log in. Add one below to use SSH; password login is off on this Mirror.'}
        </p>
      )}
      {otherLines > 0 && (
        <p className="hint">
          {otherLines === 1 ? 'One more line' : otherLines + ' more lines'} in the key file
          {otherLines === 1 ? ' was' : ' were'} set up another way (for example a key with options).
          {otherLines === 1 ? ' It is' : ' They are'} kept as is, can’t be changed here, and may
          still allow login.
        </p>
      )}
    </>
  );
}
