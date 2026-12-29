// The four fields of one developer build server, plus what root measured from the saved copy.
// Every value is plain text; nothing here is rendered as markup.
import type { DraftProblems, EndpointDraft, Fingerprints, UpdateComponent } from './model';

interface Props {
  component: UpdateComponent;
  draft: EndpointDraft;
  problems: DraftProblems;
  /** Root's fingerprints of the endpoint currently saved for this component. */
  saved: Fingerprints | null;
  locked: boolean;
  onChange: (patch: Partial<EndpointDraft>) => void;
}

function Problem({ id, text }: { id: string; text: string | undefined }) {
  return text ? (
    <small id={id} className="hint" data-tone="error">
      {text}
    </small>
  ) : null;
}

export function EndpointFields({ component, draft, problems, saved, locked, onChange }: Props) {
  const id = (name: string) => `dev-${component}-${name}`;
  const describedBy = (name: keyof EndpointDraft) =>
    problems[name] ? id(name) + '-problem' : undefined;
  return (
    <div className="stack upd-endpoint">
      <label className="field">
        Channel address
        <input
          type="url"
          inputMode="url"
          autoComplete="off"
          spellCheck={false}
          maxLength={2048}
          placeholder="https://build-server.local:8443/lumenos/channel.json"
          value={draft.url}
          disabled={locked}
          aria-invalid={problems.url ? true : undefined}
          aria-describedby={describedBy('url')}
          onChange={(e) => onChange({ url: e.currentTarget.value })}
        />
        <Problem id={id('url-problem')} text={problems.url} />
      </label>
      <label className="field">
        Signing key (public)
        <textarea
          rows={2}
          spellCheck={false}
          autoComplete="off"
          placeholder="ssh-ed25519 AAAA…"
          value={draft.key}
          disabled={locked}
          aria-invalid={problems.key ? true : undefined}
          aria-describedby={describedBy('key')}
          onChange={(e) => onChange({ key: e.currentTarget.value })}
        />
        <small className="hint">The public half only. Never paste a private key here.</small>
        <Problem id={id('key-problem')} text={problems.key} />
      </label>
      <label className="field">
        Build server certificate (CA)
        <textarea
          rows={6}
          spellCheck={false}
          autoComplete="off"
          placeholder={'-----BEGIN CERTIFICATE-----\n…\n-----END CERTIFICATE-----'}
          value={draft.pem}
          disabled={locked}
          aria-invalid={problems.pem ? true : undefined}
          aria-describedby={describedBy('pem')}
          onChange={(e) => onChange({ pem: e.currentTarget.value })}
        />
        <small className="hint">
          Used only to reach this build server for this part. It is not added to the Mirror’s
          trusted certificates.
        </small>
        <Problem id={id('pem-problem')} text={problems.pem} />
      </label>
      <label className="field">
        Certificate fingerprint (SHA-256)
        <input
          autoComplete="off"
          spellCheck={false}
          maxLength={128}
          value={draft.sha256}
          disabled={locked}
          aria-invalid={problems.sha256 ? true : undefined}
          aria-describedby={describedBy('sha256')}
          onChange={(e) => onChange({ sha256: e.currentTarget.value })}
        />
        <small className="hint">
          Copy it from the helper on your build server, not from this page. The Mirror refuses the
          certificate if the two differ.
        </small>
        <Problem id={id('sha256-problem')} text={problems.sha256} />
      </label>
      {saved ? (
        <dl className="facts upd-prints" aria-label="Saved fingerprints, measured by the Mirror">
          <div>
            <dt>Signing key fingerprint</dt>
            <dd>{saved.key}</dd>
          </div>
          <div>
            <dt>Certificate fingerprint</dt>
            <dd>{saved.ca}</dd>
          </div>
        </dl>
      ) : null}
    </div>
  );
}
