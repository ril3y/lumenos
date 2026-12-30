// The Mirror's own host key fingerprints: what ssh asks you to confirm on first connect.
import type { HostKey } from './types';

export function HostKeys({ keys }: { keys: readonly HostKey[] }) {
  if (keys.length === 0)
    return <p className="ssh-empty">The Mirror’s host keys could not be read.</p>;
  return (
    <dl className="host-keys">
      {keys.map((key) => (
        <div key={key.kind}>
          <dt>{key.label}</dt>
          <dd className="fingerprint">{key.fingerprint}</dd>
        </div>
      ))}
    </dl>
  );
}
