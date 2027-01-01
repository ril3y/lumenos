// Operating system: A/B system updates over Wi-Fi. Root decides whether this boot may take one;
// on any other install layout the tile says so plainly and offers no action. While an install is
// offered, the tile is followed by the install tile, what the restart does, and the note that
// admission is not hardware qualification.
import { Fact } from '../../components/Fact';
import { partChecking } from './autoCheck';
import { ComponentTile, type StateTone } from './ComponentTile';
import { InstallTile } from './InstallTile';
import { LiveLines } from './LiveLines';
import {
  checkedAt,
  OS_REASONS,
  OS_RUNNING_STATES,
  OS_STATE_LABELS,
  QUALIFICATION_FULL,
  QUALIFICATION_SHORT,
  restartNote,
} from './messages';
import { isMoving, layoutText, offeredVersion, unadmittedHeadline } from './presentation';
import { PausedNote } from './PausedNote';
import { offeredNotesTitle, ReleaseInfo } from './ReleaseInfo';
import { outcomeText, type FlightView } from './restart';
import { RestartTile } from './RestartTile';
import { WhatsNew } from './WhatsNew';
import type { OsUpdateStatus, UpdateOp } from './types';
import type { PartCheck } from './useChecks';

interface Props {
  os: OsUpdateStatus;
  locked: boolean;
  /** This page's own check of the part (useChecks). */
  run: PartCheck;
  /** The install this page is following, if any (restart.ts). */
  flight: FlightView;
  onRequest: (op: UpdateOp) => void;
}

const ATTENTION = [
  'failed',
  'rolled-back',
  'interrupted',
  'stale',
  'result-unconfirmed',
  'status-unavailable',
  'restart-needed',
];

function tone(state: string, offered: boolean): StateTone {
  if (offered && state === 'available') return 'offer';
  if (state === 'up-to-date' || state === 'committed') return 'ok';
  return ATTENTION.includes(state) ? 'warn' : undefined;
}

export function OsTile({ os, locked, run, flight, onRequest }: Props) {
  // The Mirror is away (or just back and checking itself): the last status is not news.
  if (flight.kind === 'restarting' || flight.kind === 'finishing' || flight.kind === 'overdue')
    return <RestartTile view={flight} />;
  return os.admitted ? (
    <AdmittedTile os={os} locked={locked} run={run} flight={flight} onRequest={onRequest} />
  ) : (
    <UnadmittedTile os={os} flight={flight} />
  );
}

function UnadmittedTile({ os, flight }: { os: OsUpdateStatus; flight: FlightView }) {
  const headline = unadmittedHeadline(os.state, os.reason);
  // A safeguard file failed its check: updates are paused, whatever else this boot reports.
  const paused = os.reason === 'update_policy_failed';
  const reason = OS_REASONS[os.reason ?? ''] ?? 'System updates are not offered on this boot.';
  return (
    <div className="upd-part" data-component="os">
      <ComponentTile
        name="os"
        title="operating system"
        version={os.version}
        state={unadmittedLabel(headline, paused, os.state)}
        tone={
          paused || headline === 'failed'
            ? 'error'
            : headline === 'restart-needed'
              ? 'warn'
              : 'quiet'
        }
        check={null}
        details={
          <div className="upd-sheet">
            {paused || headline === 'restart-needed' || headline === 'failed' ? null : (
              <p className="hint">{reason}</p>
            )}
            <ReleaseInfo progress={os.progress} offered={false} fallback={null} />
            <dl className="facts">
              <Fact label="Installed" value={os.version} />
              <Fact label="Install layout" value={layoutText(os.layout, os.slot)} />
            </dl>
          </div>
        }
      >
        <p className="upd-meta upd-place">{layoutText(os.layout, os.slot)}</p>
        {paused ? (
          <PausedNote os={os} place="tile" />
        ) : (
          <LiveLines progress={os.progress} system flight={flight} />
        )}
      </ComponentTile>
      {paused ? <PausedNote os={os} place="below" /> : null}
    </div>
  );
}

/** The state line when this boot does not admit OS updates. */
function unadmittedLabel(
  headline: ReturnType<typeof unadmittedHeadline>,
  paused: boolean,
  state: string | undefined,
): string {
  if (headline === 'restart-needed') return OS_STATE_LABELS['restart-needed']!;
  if (paused) return state === 'rolled-back' ? OS_STATE_LABELS['rolled-back']! : 'Updates paused';
  if (headline === 'failed') return OS_STATE_LABELS.failed!;
  return headline === 'confirming' ? 'Confirming this system boot…' : OS_STATE_LABELS.unavailable!;
}

function AdmittedTile({ os, locked, run, flight, onRequest }: Props) {
  const state = os.state ?? 'unavailable';
  const running = OS_RUNNING_STATES.includes(state);
  const installed = os.installed ?? os.version;
  const ahead = Boolean(installed && os.available && installed !== os.available && !os.has_update);
  const knownBad = Boolean(os.progress?.known_bad);
  const offered = Boolean(os.has_update && !knownBad);
  // After a system update: where the new things are, from the installed release's own notes.
  const followed = flight.kind === 'outcome' && flight.part === 'os' ? flight : null;
  const justUpdated = followed?.result === 'updated';
  const updated = justUpdated || (os.progress?.phase === 'committed' && os.progress.this_boot);
  const label = justUpdated
    ? (outcomeText(followed)?.text ?? '')
    : state === 'up-to-date' && ahead
      ? 'A newer build is installed'
      : state === 'available' && offered && os.available
        ? os.available + ' available'
        : OS_STATE_LABELS[state] || 'Check the update status';
  const notesTitle = offeredNotesTitle(os.progress, offered);
  // While this part's own install runs (download, restart, trial), the tile shows its progress;
  // a disabled install tile would only repeat it. Blocked by anything else, it stays and says why.
  const ownRun = ['installing', 'rebooting'].includes(state) || isMoving(os.progress);
  const install = (offered && !ownRun) || Boolean(os.can_install);
  // A running check says so in the state line; the updater's first report is not awaited aloud.
  const checking = run.phase === 'checking' || partChecking(os);
  return (
    <div className="upd-part" data-component="os">
      <ComponentTile
        name="os"
        title="operating system"
        version={installed}
        state={label}
        tone={justUpdated ? 'ok' : tone(state, offered)}
        checked={os.last_check ?? null}
        check={{ disabled: locked || !os.can_check, onClick: () => onRequest('os-check') }}
        checking={checking}
        run={run}
        upToDate={state === 'up-to-date' && !ahead}
        details={<OsDetails os={os} installed={installed} offered={offered} />}
      >
        <p className="upd-meta upd-place">{layoutText(os.layout, os.slot)}</p>
        {notesTitle ? <p className="upd-meta upd-offer-notes">{notesTitle}</p> : null}
        {knownBad && os.has_update ? (
          <p className="upd-meta">{offeredVersion(installed, os.available, true, true)}</p>
        ) : null}
        <LiveLines progress={os.progress} system flight={flight} />
        {updated && os.progress?.installed_notes ? (
          <WhatsNew notes={os.progress.installed_notes} version={installed} />
        ) : null}
        {os.progress_withheld && !checking ? (
          <p className="upd-meta">
            {running
              ? 'Waiting for the system updater’s first report on this request.'
              : 'The system updater left no report for this request. Check again to see where things stand.'}
          </p>
        ) : null}
        {state === 'status-unavailable' ? (
          <p className="upd-banner" data-tone="warn" role="status">
            The system updater’s status could not be read. Nothing is assumed; refresh to try again.
          </p>
        ) : null}
      </ComponentTile>
      {install ? (
        <InstallTile
          name="os"
          title={'install ' + (os.available ?? 'update')}
          disabled={locked || !os.can_install}
          why={
            running
              ? 'Install stays disabled while an update runs.'
              : 'Install stays disabled until a newer eligible release is checked.'
          }
          onInstall={() => onRequest('os-install')}
        />
      ) : null}
      {install || !os.hardware_qualified ? (
        <p className="upd-note">
          {install ? <span>{restartNote(installed)}</span> : null}
          {install && !os.hardware_qualified ? ' ' : null}
          {!os.hardware_qualified ? (
            <span className="upd-qualification" data-testid="os-qualification">
              {QUALIFICATION_SHORT}
            </span>
          ) : null}
        </p>
      ) : null}
    </div>
  );
}

function OsDetails({
  os,
  installed,
  offered,
}: {
  os: OsUpdateStatus;
  installed: string | null;
  offered: boolean;
}) {
  return (
    <div className="upd-sheet">
      <ReleaseInfo progress={os.progress} offered={offered} fallback={null} />
      <dl className="facts">
        <Fact label="Installed" value={installed} />
        <Fact
          label="Available"
          value={offeredVersion(installed, os.available, os.has_update, os.progress?.known_bad)}
        />
        <Fact label="Last checked" value={checkedAt(os.last_check)} />
        {os.progress?.file ? <Fact label="Fetching" value={os.progress.file} /> : null}
        <Fact label="Install layout" value={layoutText(os.layout, os.slot)} />
        <Fact
          label="Hardware qualification"
          value={os.hardware_qualified ? 'Recorded' : 'Not recorded'}
        />
      </dl>
      {!os.hardware_qualified ? <p className="hint upd-warn-text">{QUALIFICATION_FULL}</p> : null}
      {os.channel ? <p className="upd-channel">Default stable channel: {os.channel}</p> : null}
      <p className="hint">
        Installing restarts the Mirror, which usually takes 2 to 5 minutes. Keep this page open: it
        says when the Mirror is back and how the update went. Sign in again if asked.
      </p>
      <p className="hint">
        Signed system files are verified in the inactive slot. A healthy trial is kept; an unhealthy
        trial falls back to the current system.
      </p>
    </div>
  );
}
