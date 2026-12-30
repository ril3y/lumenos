// One part's status tile (mirror software or operating system): the installed version, the state
// in a line, live lines from the caller, when it was last checked, Check now and a Details sheet
// for everything that would make the tile tall (release notes, what changes, channel, layout).
import { useState, type ReactNode } from 'react';
import { Icon } from '../../components/Icon';
import { Sheet } from '../../components/Sheet';
import { checkedShort } from './messages';

export type StateTone = 'ok' | 'offer' | 'warn' | 'quiet' | undefined;

interface Props {
  name: 'ui' | 'os';
  title: string;
  version: string | null | undefined;
  state: string;
  tone?: StateTone;
  /** Unix seconds of the last check; the line is left out when undefined. */
  checked?: number | null;
  /** Check now, or null when this part cannot be checked at all on this boot. */
  check: { disabled: boolean; onClick: () => void } | null;
  /** The Details sheet's content. */
  details: ReactNode;
  children?: ReactNode;
}

function StateMark({ tone }: { tone: StateTone }) {
  if (tone === 'ok') return <Icon name="check" />;
  if (tone === 'offer' || tone === 'warn') return <i className="upd-dot" aria-hidden="true" />;
  return null;
}

export function ComponentTile({
  name,
  title,
  version,
  state,
  tone,
  checked,
  check,
  details,
  children,
}: Props) {
  const [open, setOpen] = useState(false);
  const titleId = 'upd-' + name + '-title';
  return (
    <section className={'tile upd-tile upd-tile-' + name} aria-labelledby={titleId}>
      <h3 id={titleId} className="tile-title">
        {title}
      </h3>
      <p className="upd-version" data-long={(version ?? 'Not recorded').length > 8 || undefined}>
        {version ?? 'Not recorded'}
      </p>
      <p className="upd-state" data-tone={tone}>
        <StateMark tone={tone} />
        <span>{state}</span>
      </p>
      {children}
      {checked !== undefined && checked !== null ? (
        <p className="upd-meta">{checkedShort(checked)}</p>
      ) : null}
      <div className="upd-tile-actions">
        {check ? (
          <button
            type="button"
            className="upd-check"
            disabled={check.disabled}
            onClick={check.onClick}
          >
            Check now
          </button>
        ) : null}
        <button type="button" className="upd-more" onClick={() => setOpen(true)}>
          <span>Details</span>
          <Icon name="next" />
        </button>
      </div>
      <Sheet open={open} title={title} onClose={() => setOpen(false)}>
        {details}
      </Sheet>
    </section>
  );
}
