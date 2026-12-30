// "Save this key now": the one-time key, its QR code and the key-free agent setup block, in a
// sheet over the Agents page. It stays mounted (empty while hidden), and closing the sheet hides
// the key, as "I saved it" does.
import { useRef } from 'react';
import { Icon } from '../../components/Icon';
import { Sheet } from '../../components/Sheet';
import { useStatus } from '../../hooks/useStatus';
import { KeyQr } from './KeyQr';

interface Props {
  /** The one-time key, or null when nothing is shown. */
  secret: string | null;
  setup: string;
  onHide: () => void;
}

export function OneTimeKey({ secret, setup, onHide }: Props) {
  const status = useStatus();
  const field = useRef<HTMLTextAreaElement>(null);

  const copySetup = async () => {
    try {
      await navigator.clipboard.writeText(field.current?.value ?? '');
      status('Agent setup copied. Save the key separately.');
    } catch {
      field.current?.focus();
      field.current?.select();
      status('Select and copy the setup text. Save the key separately.');
    }
  };

  return (
    <Sheet
      open={secret !== null}
      title="Save this key now"
      onClose={onHide}
      className="agents-secret-sheet"
      keepMounted
    >
      <section
        id="secret"
        className="secret"
        hidden={secret === null}
        aria-label="Save this key now"
      >
        <p>
          It is shown once and hides itself after a minute. Anyone with it can use its permissions.
        </p>
        <div className="secret-body">
          <pre id="key">{secret ?? ''}</pre>
          <div id="qr">{secret ? <KeyQr value={secret} /> : null}</div>
        </div>
        <label htmlFor="agent-setup">Agent setup (the key is kept separate)</label>
        <textarea
          id="agent-setup"
          ref={field}
          readOnly
          rows={12}
          spellCheck={false}
          value={setup}
        />
        <p className="hint">
          Copy the one-time key into the agent&apos;s private token file on its own. The setup block
          contains no key.
        </p>
        <div className="actions">
          <button
            id="copy-setup"
            type="button"
            className="secondary"
            onClick={() => void copySetup()}
          >
            <Icon name="copy" />
            Copy agent setup
          </button>
          <button id="hide" type="button" className="primary" onClick={onHide}>
            I saved it — hide key
          </button>
        </div>
      </section>
    </Sheet>
  );
}
