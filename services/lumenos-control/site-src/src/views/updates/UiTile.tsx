// Mirror software (the display UI channel): its status tile, the install tile while a newer
// release is offered, and a Details sheet with what changes and where it comes from.
import { Fact } from '../../components/Fact';
import { partChecking } from './autoCheck';
import { ComponentTile, type StateTone } from './ComponentTile';
import { InstallTile } from './InstallTile';
import { LiveLines } from './LiveLines';
import { checkedAt, RUNNING_STATES, STATE_LABELS } from './messages';
import { isMoving, offeredVersion } from './presentation';
import { offeredNotesTitle, ReleaseInfo } from './ReleaseInfo';
import type { FlightView } from './restart';
import type { UiUpdateStatus, UpdateOp } from './types';
import type { PartCheck } from './useChecks';

interface Props {
  ui: UiUpdateStatus;
  /** Disable every button (a request is in flight or the last read failed). */
  locked: boolean;
  /** This page's own check of the part (useChecks). */
  run: PartCheck;
  /** The install this page is following, if any (restart.ts). */
  flight: FlightView;
  onRequest: (op: UpdateOp) => void;
}

const ATTENTION = ['failed', 'rolled-back', 'rollback-failed', 'interrupted', 'recovery-required'];

function tone(state: string, offered: boolean): StateTone {
  if (offered && state === 'available') return 'offer';
  if (state === 'up-to-date') return 'ok';
  return ATTENTION.includes(state) ? 'warn' : undefined;
}

export function UiTile({ ui, locked, run, flight, onRequest }: Props) {
  const running = RUNNING_STATES.includes(ui.state);
  const notDowngraded = Boolean(
    ui.available && !ui.has_update && ui.installed && ui.available !== ui.installed,
  );
  const fallback = ui.available ? { name: 'ui', from: ui.installed, to: ui.available } : null;
  const label =
    ui.state === 'up-to-date' && notDowngraded
      ? 'A newer build is installed'
      : ui.state === 'available' && ui.has_update && ui.available
        ? ui.available + ' available'
        : STATE_LABELS[ui.state] || 'Check the update status';
  const notesTitle = offeredNotesTitle(ui.progress, ui.has_update);
  const recovery = ui.state === 'recovery-required';
  const knownBad = Boolean(ui.progress?.known_bad);
  // While this part's own install runs, the tile shows its progress; a disabled install tile
  // would only repeat it. Blocked by anything else, the install tile stays and says why.
  const ownRun = ui.state === 'installing' || isMoving(ui.progress);
  // A running check says so in the state line; the updater's first report is not awaited aloud.
  const checking = run.phase === 'checking' || partChecking(ui);
  return (
    <div className="upd-part" data-component="ui">
      <ComponentTile
        name="ui"
        title="mirror software"
        version={ui.installed}
        state={label}
        tone={tone(ui.state, ui.has_update)}
        checked={ui.last_check}
        check={{ disabled: locked || !ui.can_check, onClick: () => onRequest('check') }}
        checking={checking}
        run={run}
        upToDate={ui.state === 'up-to-date' && !notDowngraded}
        details={<UiDetails ui={ui} notDowngraded={notDowngraded} fallback={fallback} />}
      >
        {notesTitle ? <p className="upd-meta upd-offer-notes">{notesTitle}</p> : null}
        {knownBad && ui.has_update ? (
          <p className="upd-meta">
            {offeredVersion(ui.installed, ui.available, ui.has_update, knownBad)}
          </p>
        ) : null}
        <LiveLines progress={ui.progress} system={false} flight={flight} />
        {ui.progress_withheld && !checking ? (
          <p className="upd-meta">
            {running
              ? 'Waiting for the updater’s first report on this request.'
              : 'The updater left no report for this request; the state above comes from the job.'}
          </p>
        ) : null}
      </ComponentTile>
      {(ui.has_update && !knownBad && !ownRun) || ui.can_install || recovery ? (
        <InstallTile
          name="ui"
          title={recovery ? 'finish recovery' : 'install ' + (ui.available ?? 'update')}
          disabled={locked || !ui.can_install}
          why={
            running
              ? 'Install stays disabled while an updater is running.'
              : 'Install stays disabled until a newer eligible release is checked.'
          }
          onInstall={() => onRequest('install')}
        />
      ) : null}
    </div>
  );
}

function UiDetails({
  ui,
  notDowngraded,
  fallback,
}: {
  ui: UiUpdateStatus;
  notDowngraded: boolean;
  fallback: { name: string; from: string | null; to: string } | null;
}) {
  return (
    <div className="upd-sheet">
      <ReleaseInfo progress={ui.progress} offered={ui.has_update} fallback={fallback} />
      {notDowngraded ? (
        <p className="hint">
          {'The signed channel has ' +
            ui.available +
            '. This Mirror has ' +
            ui.installed +
            '; it will not be downgraded.'}
        </p>
      ) : null}
      <dl className="facts">
        <Fact label="Installed" value={ui.installed} />
        <Fact
          label="Available"
          value={offeredVersion(ui.installed, ui.available, ui.has_update, ui.progress?.known_bad)}
        />
        <Fact label="Last checked" value={checkedAt(ui.last_check)} />
        {ui.progress?.file ? <Fact label="Fetching" value={ui.progress.file} /> : null}
      </dl>
      {ui.progress === null && !ui.progress_withheld ? (
        <p className="hint">Live progress is unavailable; the state comes from the updater.</p>
      ) : null}
      <p className="upd-channel">Default stable channel: {ui.channel}</p>
      <p className="hint">
        Signed releases are verified before activation. The display restarts and is checked; an
        unhealthy update restores the previous version.
      </p>
    </div>
  );
}
