// One part's status tile (mirror software or operating system): the installed version, the state
// in a line, live lines from the caller, when it was last checked, Check now and a Details sheet
// for everything that would make the tile tall (release notes, what changes, channel, layout).
// A check shows here, where the owner is looking: "Checking…" over a moving bar, then the result
// ("Up to date · checked just now", the offered version, or why the request was refused).
import { useState, type ReactNode } from 'react';
import { Icon } from '../../components/Icon';
import { Sheet } from '../../components/Sheet';
import { checkedShort } from './messages';
import type { PartCheck } from './useChecks';

export type StateTone = 'ok' | 'offer' | 'warn' | 'error' | 'quiet' | undefined;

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
  /** A check of this part is running (this page's request or the server's state). */
  checking?: boolean;
  /** This page's own check of the part: waiting, just finished, or refused. */
  run?: PartCheck;
  /** The state line is the plain "Up to date": a check that just finished is named beside it. */
  upToDate?: boolean;
  /** The Details sheet's content. */
  details: ReactNode;
  children?: ReactNode;
}

function StateMark({ tone }: { tone: StateTone }) {
  if (tone === 'ok') return <Icon name="check" />;
  if (tone === 'offer' || tone === 'warn' || tone === 'error')
    return <i className="upd-dot" aria-hidden="true" />;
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
  checking = false,
  run = {},
  upToDate = false,
  details,
  children,
}: Props) {
  const [open, setOpen] = useState(false);
  const titleId = 'upd-' + name + '-title';
  const waiting = !checking && run.phase === 'waiting';
  const settled = !checking && !waiting;
  const justNow = settled && run.done === true;
  const shownTone = settled ? tone : undefined;
  const line = checking
    ? 'Checking…'
    : waiting
      ? 'Waiting to check…'
      : state + (justNow && upToDate ? ' · checked just now' : '');
  return (
    <section className={'tile upd-tile upd-tile-' + name} aria-labelledby={titleId}>
      <h3 id={titleId} className="tile-title">
        {title}
      </h3>
      <p className="upd-version" data-long={(version ?? 'Not recorded').length > 8 || undefined}>
        {version ?? 'Not recorded'}
      </p>
      <p className="upd-state" data-tone={shownTone} data-checking={checking || undefined}>
        <StateMark tone={shownTone} />
        <span>{line}</span>
      </p>
      {checking ? (
        <div className="upd-checking">
          <progress aria-label={'Checking ' + title + ' on the signed channel'} />
        </div>
      ) : null}
      {children}
      {settled && run.error ? (
        <p className="upd-meta upd-check-error" data-tone="error">
          {run.error}
        </p>
      ) : null}
      {!settled || (justNow && upToDate) ? null : justNow ? (
        <p className="upd-meta upd-checked">Checked just now</p>
      ) : checked !== undefined && checked !== null ? (
        <p className="upd-meta upd-checked">{checkedShort(checked)}</p>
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
