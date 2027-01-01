// node --experimental-strip-types --test tests/update-restart.test.mjs
// Following an install across the Mirror's restart: pure TypeScript with no imports.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as M from '../src/views/updates/restart.ts';
import { featureLink } from '../src/views/updates/whatsNew.ts';

const T0 = 1_800_000_000_000;
const MIN = 60_000;
const progress = (phase, fields = {}) => ({
  phase,
  result: null,
  available: '0.7.5',
  stale: false,
  this_boot: true,
  installed_notes: null,
  ...fields,
});
const os = (fields = {}) => ({
  admitted: true,
  state: 'available',
  reason: null,
  version: '0.7.4',
  installed: '0.7.4',
  available: '0.7.5',
  job: null,
  progress: null,
  ...fields,
});
const ui = (fields = {}) => ({
  state: 'up-to-date',
  installed: '0.6.9',
  available: '0.6.9',
  job: null,
  progress: null,
  ...fields,
});
const status = (osFields = {}, uiFields = {}) => ({
  kind: 'status',
  status: { os: os(osFields), ui: ui(uiFields) },
});
const unreachable = (last = null) => ({ kind: 'unreachable', last });
const SIGNED_OUT = { kind: 'signed-out' };
const started = () => M.beginFlight('os', '0.7.4', '0.7.5', T0);
const DOWNLOADING = status({ state: 'installing', progress: progress('downloading') });
const STAGED = status({ state: 'rebooting', progress: progress('staged', { result: 'staged' }) });
const TRIAL = status({
  admitted: false,
  state: 'unavailable',
  reason: 'boot_check_pending',
  version: '0.7.5',
  installed: '0.7.5',
  progress: progress('trial', { this_boot: true }),
});
const COMMITTED = status({
  state: 'committed',
  version: '0.7.5',
  installed: '0.7.5',
  progress: progress('committed'),
});
const ROLLED_BACK = status({ state: 'rolled-back', progress: progress('rolled_back') });

/** Feed readings in order, one every `gap` ms; returns every step. */
function run(flight, readings, gap = 3000, from = T0) {
  const steps = [];
  let current = flight;
  readings.forEach((reading, index) => {
    const result = M.step(current, reading, from + index * gap);
    current = result.flight;
    steps.push(result);
  });
  return steps;
}
const kinds = (steps) => steps.map((s) => s.view.kind);

test('an install that reaches its restart shows restarting, with no error', () => {
  const steps = run(started(), [DOWNLOADING, STAGED]);
  assert.deepEqual(kinds(steps), ['installing', 'restarting']);
  const view = steps[1].view;
  assert.equal(view.told, true);
  assert.equal(view.from, '0.7.4');
  assert.equal(view.to, '0.7.5');
  assert.equal(view.since, T0 + 3000);
  const words = M.waitText(view);
  assert.equal(words.tone, 'info');
  assert.equal(words.headline, 'The update is installed. The Mirror is restarting.');
  assert.match(words.detail, /usually takes 2 to 5 minutes/);
  assert.match(words.detail, /Keep this page open/);
  assert.equal(steps[1].flight.restartAt, T0 + 3000);
});

test('requests that fail while the Mirror restarts are expected, and the clock keeps its start', () => {
  const steps = run(started(), [STAGED, unreachable(), unreachable(), unreachable()]);
  assert.deepEqual(kinds(steps), ['restarting', 'restarting', 'restarting', 'restarting']);
  for (const s of steps) {
    assert.equal(s.view.since, T0);
    assert.equal(s.view.told, true);
    assert.equal(M.isAway(s.view), true);
    assert.equal(M.waitText(s.view).tone, 'info');
  }
});

test('requests that start failing during the install, before the restart was reported, also wait', () => {
  const last = DOWNLOADING.status;
  const steps = run(started(), [DOWNLOADING, unreachable(last)]);
  assert.equal(steps[1].view.kind, 'restarting');
  assert.equal(steps[1].view.told, false);
  assert.match(M.waitText(steps[1].view).headline, /stopped answering/);
  // It answered again and is still downloading: that was a dropped connection, not the restart.
  const back = M.step(steps[1].flight, DOWNLOADING, T0 + 9000);
  assert.equal(back.view.kind, 'installing');
  assert.equal(back.flight.restartAt, null);
});

test('a failed read with no install in flight is not a restart', () => {
  assert.equal(M.step(null, unreachable(status().status), T0).view.kind, 'none');
  assert.equal(M.step(null, unreachable(null), T0).view.kind, 'none');
  // An install this page did not start (automatic, or another tab) is picked up from the status.
  const auto = M.step(null, unreachable(STAGED.status), T0);
  assert.equal(auto.view.kind, 'restarting');
  assert.equal(auto.view.told, true);
  assert.equal(auto.flight.to, '0.7.5');
  const refused = status({ state: 'restart-needed', progress: progress('staged') }).status;
  assert.equal(M.step(null, unreachable(refused), T0).view.kind, 'none');
});

test('back with the same session: checking the new version, then the result from the Mirror', () => {
  const steps = run(started(), [STAGED, unreachable(), TRIAL, COMMITTED]);
  assert.deepEqual(kinds(steps), ['restarting', 'restarting', 'finishing', 'outcome']);
  assert.equal(steps[2].view.since, T0);
  assert.match(M.waitText(steps[2].view).headline, /is back and is checking the new version/);
  const view = steps[3].view;
  assert.equal(view.result, 'updated');
  assert.deepEqual(M.outcomeText(view), { text: 'Updated to LumenOS 0.7.5.', tone: 'ok' });
  assert.equal(steps[3].flight, null, 'shown once: nothing is remembered afterwards');
});

test('back without a session: the sign-in message, then the result after signing in', () => {
  const steps = run(started(), [STAGED, unreachable(), SIGNED_OUT]);
  assert.deepEqual(steps[2].view, { kind: 'sign-in', restarted: true });
  assert.ok(steps[2].flight, 'the flight is kept for after sign-in');
  assert.equal(
    M.signInNotice(steps[2].flight, T0 + MIN),
    'The Mirror restarted to finish updating. Sign in to see the result.',
  );
  // The page was reloaded: the flight comes back from sessionStorage.
  const stored = M.parseFlight(M.serializeFlight(steps[2].flight), T0 + 4 * MIN);
  assert.equal(M.signInNotice(stored, T0 + 4 * MIN), M.SIGN_IN_RESTARTED);
  assert.equal(M.signInNotice(stored, T0 + 61 * MIN), null, 'a session that ends much later');
  const after = M.step(stored, COMMITTED, T0 + 4 * MIN);
  assert.equal(M.outcomeText(after.view).text, 'Updated to LumenOS 0.7.5.');
  assert.equal(after.flight, null);
  assert.equal(M.signInNotice(after.flight, T0), null);
});

test('a session lost before any restart was seen says only that an update was running', () => {
  const lost = M.step(started(), SIGNED_OUT, T0 + 1000);
  assert.deepEqual(lost.view, { kind: 'sign-in', restarted: false });
  assert.equal(M.signInNotice(lost.flight, T0 + 1000), M.SIGN_IN_UPDATING);
  assert.equal(M.step(null, SIGNED_OUT, T0).view.kind, 'none');
  assert.equal(M.signInNotice(M.beginFlight('ui', '0.6.9', '0.7.0', T0), T0), null);
});

test('the new version did not start: the Mirror went back, in plain words', () => {
  const steps = run(started(), [STAGED, unreachable(), ROLLED_BACK]);
  const view = steps[2].view;
  assert.equal(view.result, 'went-back');
  assert.deepEqual(M.outcomeText(view), {
    text: 'The update did not start correctly, so the Mirror went back to 0.7.4. Nothing was lost.',
    tone: 'warn',
  });
  assert.equal(steps[2].flight, null);
  // Back on the old version with no rollback record: say what runs, claim no cause.
  const same = M.step(
    steps[1].flight,
    status({ state: 'available', progress: progress('available') }),
    T0 + 3 * MIN,
  );
  assert.equal(same.view.result, 'not-installed');
  assert.match(
    M.outcomeText(same.view).text,
    /still runs 0\.7\.4\. LumenOS 0\.7\.5 was not installed/,
  );
});

test('a result the Mirror never confirmed is left to the existing text, and the flight ends', () => {
  for (const state of ['stale', 'result-unconfirmed', 'failed', 'interrupted', 'restart-needed']) {
    const flight = run(started(), [STAGED, unreachable()])[1].flight;
    const result = M.step(
      flight,
      status({ state, progress: progress('rebooting', { stale: true, this_boot: false }) }),
      T0 + 5 * MIN,
    );
    assert.deepEqual(result, { flight: null, view: { kind: 'none' } }, state);
  }
});

test('thirty minutes away: the Mirror has not come back, and the page keeps checking slowly', () => {
  const flight = run(started(), [STAGED])[0].flight;
  const almost = M.step(flight, unreachable(), T0 + 30 * MIN);
  assert.equal(almost.view.kind, 'restarting');
  const late = M.step(flight, unreachable(), T0 + 30 * MIN + 1);
  assert.equal(late.view.kind, 'overdue');
  assert.ok(late.flight);
  const words = M.waitText(late.view);
  assert.equal(words.tone, 'warn');
  assert.equal(
    words.headline + ' ' + words.detail,
    'The Mirror has not come back. It may still be restarting; if this stays, it needs a look in person. This page keeps checking.',
  );
  assert.equal(M.pollDelay(late.view, T0 + 31 * MIN, true), 30_000);
  // It does come back after all: the result is still told.
  assert.equal(M.step(late.flight, COMMITTED, T0 + 40 * MIN).view.result, 'updated');
});

test('polling backs off gently, and a hidden tab does not poll at all', () => {
  const view = run(started(), [STAGED])[0].view;
  assert.equal(M.pollDelay(view, T0 + 10_000, true), 3000);
  assert.equal(M.pollDelay(view, T0 + 2 * MIN, true), 5000);
  assert.equal(M.pollDelay(view, T0 + 10 * MIN, true), 10_000);
  assert.equal(M.pollDelay(view, T0 + 10_000, false), null);
  assert.equal(
    M.pollDelay({ kind: 'finishing', from: null, to: null, since: T0 }, T0, false),
    null,
  );
  assert.equal(M.pollDelay({ kind: 'finishing', from: null, to: null, since: T0 }, T0, true), 2000);
  assert.equal(M.pollDelay({ kind: 'none' }, T0, true), null);
  assert.equal(
    M.pollDelay(
      { kind: 'outcome', part: 'os', result: 'updated', version: '1', to: '1' },
      T0,
      true,
    ),
    null,
  );
  // Visible again: the very next reading continues from where it was.
  assert.equal(M.step(run(started(), [STAGED])[0].flight, unreachable(), T0 + MIN).view.since, T0);
});

test('a Mirror software install does not restart the system: it says when it is done', () => {
  const flight = M.beginFlight('ui', '0.6.9', '0.7.0', T0);
  const installing = status({}, { state: 'installing', progress: progress('downloading') });
  const done = status({}, { state: 'up-to-date', installed: '0.7.0', available: '0.7.0' });
  const steps = run(flight, [installing, installing, done]);
  assert.deepEqual(kinds(steps), ['installing', 'installing', 'outcome']);
  assert.deepEqual(M.outcomeText(steps[2].view), {
    text: 'Mirror software is now 0.7.0. The Mirror’s screen reloaded.',
    tone: 'ok',
  });
  assert.equal(steps[2].flight, null);
  // A failed read is an ordinary error there, never "restarting".
  assert.equal(M.isAway(M.step(flight, unreachable(installing.status), T0).view), false);
  const back = M.step(flight, status({}, { state: 'rolled-back' }), T0 + MIN);
  assert.match(M.outcomeText(back.view).text, /went back to 0\.6\.9\. Nothing was lost\./);
  const failed = M.step(flight, status({}, { state: 'failed' }), T0 + MIN);
  assert.deepEqual(failed, { flight: null, view: { kind: 'none' } });
});

test('an install seen running that this page did not start is followed too', () => {
  const job = { op: 'os-install' };
  const adopted = M.step(null, status({ state: 'installing', job }), T0);
  assert.equal(adopted.view.kind, 'installing');
  assert.deepEqual(adopted.flight, M.beginFlight('os', '0.7.4', '0.7.5', T0));
  assert.equal(M.step(null, STAGED, T0).view.kind, 'restarting');
  assert.equal(M.step(null, status(), T0).flight, null);
  assert.equal(M.step(null, COMMITTED, T0).view.kind, 'none', 'an old result is not re-announced');
  const uiJob = M.step(null, status({}, { state: 'installing', job: { op: 'install' } }), T0);
  assert.equal(uiJob.flight.part, 'ui');
});

test('a just-accepted install that the status does not show yet is given a minute', () => {
  assert.equal(M.step(started(), status(), T0 + 5000).view.kind, 'installing');
  assert.deepEqual(M.step(started(), status(), T0 + 2 * MIN), {
    flight: null,
    view: { kind: 'none' },
  });
});

test('stale or damaged sessionStorage is ignored', () => {
  const good = M.serializeFlight({ ...started(), restartAt: T0 + 1000, told: true });
  assert.deepEqual(M.parseFlight(good, T0 + MIN), {
    ...started(),
    restartAt: T0 + 1000,
    told: true,
  });
  assert.equal(M.parseFlight(good, T0 + M.STALE_MS + 1), null, 'too old to mean anything');
  assert.equal(M.parseFlight(good, T0 - 10 * MIN), null, 'from the future');
  for (const raw of [null, '', 'x', '[]', '7', '{}', '{"part":"boot","startedAt":1}'])
    assert.equal(M.parseFlight(raw, T0), null, String(raw));
  assert.equal(M.parseFlight(JSON.stringify({ part: 'os', startedAt: 'now' }), T0), null);
  const odd = M.parseFlight(
    JSON.stringify({ part: 'os', startedAt: T0, from: 7, to: 'x'.repeat(200), told: true }),
    T0,
  );
  assert.deepEqual(odd, {
    part: 'os',
    from: null,
    to: null,
    startedAt: T0,
    restartAt: null,
    told: false,
    retrying: false,
  });
});

test('elapsed time reads plainly, and no message uses a dash for a pause', () => {
  assert.equal(M.elapsedText(0), '0 s');
  assert.equal(M.elapsedText(45_900), '45 s');
  assert.equal(M.elapsedText(125_000), '2 min 05 s');
  assert.equal(M.elapsedText(-5), '0 s');
  const views = [
    { kind: 'restarting', told: true, retrying: false, from: 'a', to: 'b', since: 0 },
    { kind: 'restarting', told: false, retrying: true, from: 'a', to: 'b', since: 0 },
    { kind: 'finishing', from: 'a', to: 'b', since: 0 },
    { kind: 'overdue', from: 'a', to: 'b', since: 0 },
  ];
  const texts = views.flatMap((v) => Object.values(M.waitText(v)));
  texts.push(M.SIGN_IN_RESTARTED, M.SIGN_IN_UPDATING, M.SIGN_IN_GAP);
  for (const part of ['os', 'ui'])
    for (const result of ['updated', 'went-back', 'not-installed'])
      texts.push(M.outcomeText({ kind: 'outcome', part, result, version: '1', to: '2' }).text);
  for (const text of texts) assert.doesNotMatch(text, /[—–]/, text);
  assert.equal(M.waitText({ kind: 'none' }), null);
  assert.equal(M.outcomeText({ kind: 'none' }), null);
});

test('a release note that names a page of this site gets a link; others are left as written', () => {
  assert.deepEqual(featureLink('Camera view: look in on the room from this site'), {
    hash: '#mirror/look',
    label: 'Open Camera view',
  });
  assert.equal(featureLink('Apps can now be installed from the app store').hash, '#apps');
  assert.equal(featureLink('Faster start after a restart'), null);
});

// Review findings B1 to B5.
const FAILED = status({
  state: 'failed',
  version: '0.7.5',
  installed: '0.7.5',
  progress: progress('failed', { result: 'error', last_error: 'a later check failed' }),
});
const REFUSED = status({
  state: 'restart-needed',
  version: '0.7.5',
  installed: '0.7.5',
  progress: progress('staged', { result: 'reboot-refused', last_error: 'reboot refused' }),
});

test('B1: a shown result holds only while the Mirror record is unchanged; any failure ends it', () => {
  const shown = run(started(), [STAGED, unreachable(), COMMITTED])[2].view;
  assert.equal(shown.result, 'updated');
  assert.equal(M.heldOutcome(shown, COMMITTED), shown, 'the same record again keeps it');
  for (const later of [FAILED, REFUSED, unreachable(COMMITTED.status), SIGNED_OUT])
    assert.deepEqual(M.heldOutcome(shown, later), { kind: 'none' });
  // A check (or any new job) of the part supersedes it too, and so does its result.
  const job = { op: 'os-check', id: 'a'.repeat(32), phase: 'running' };
  const checking = status({ ...COMMITTED.status.os, state: 'checking', job });
  assert.deepEqual(M.heldOutcome(shown, checking), { kind: 'none' });
  const checked = status({
    ...COMMITTED.status.os,
    state: 'up-to-date',
    progress: progress('up_to_date'),
  });
  assert.deepEqual(M.heldOutcome(shown, checked), { kind: 'none' });
  // Mirror software: the same rule.
  const done = status({}, { state: 'up-to-date', installed: '0.7.0', available: '0.7.0' });
  const ui = M.step(M.beginFlight('ui', '0.6.9', '0.7.0', T0), done, T0 + MIN).view;
  assert.equal(M.heldOutcome(ui, done), ui);
  assert.deepEqual(M.heldOutcome(ui, status({}, { state: 'failed', installed: '0.7.0' })), {
    kind: 'none',
  });
  assert.deepEqual(M.heldOutcome(ui, status({}, { state: 'checking', installed: '0.7.0' })), {
    kind: 'none',
  });
  assert.deepEqual(M.heldOutcome({ kind: 'none' }, COMMITTED), { kind: 'none' });
});

test('B2: an unreadable status gives no verdict, whatever version the system names', () => {
  const flight = run(started(), [STAGED, unreachable()])[1].flight;
  const unreadable = (version) =>
    status({ state: 'status-unavailable', version, installed: null, progress: null });
  for (const version of ['0.7.5', '0.7.4']) {
    const result = M.step(flight, unreadable(version), T0 + 3 * MIN);
    assert.equal(result.view.kind, 'finishing', version);
    assert.ok(result.flight, 'still following');
    // Nothing is known of the check: no claim that it is being checked, no time estimate.
    assert.deepEqual(M.waitText(result.view), {
      headline: 'The Mirror is responding. Waiting for the update result.',
      detail: 'Keep this page open to see the result.',
      tone: 'info',
    });
    assert.equal(M.outcomeText(result.view), null);
  }
  // Not for ever: past the limit the page stops following, still with no verdict.
  assert.deepEqual(M.step(flight, unreadable('0.7.5'), T0 + 31 * MIN), {
    flight: null,
    view: { kind: 'none' },
  });
  // The target version running without a committed record is not yet a success.
  const bare = status({
    state: 'up-to-date',
    version: '0.7.5',
    installed: '0.7.5',
    progress: progress('up_to_date'),
  });
  assert.notEqual(M.step(flight, bare, T0 + 3 * MIN).view.kind, 'outcome');
});

test('B2: a committed record for a different version is not this install succeeding', () => {
  const flight = run(started(), [STAGED, unreachable()])[1].flight;
  const other = status({
    state: 'committed',
    version: '0.7.6',
    installed: '0.7.6',
    progress: progress('committed'),
  });
  assert.deepEqual(M.step(flight, other, T0 + 3 * MIN), { flight: null, view: { kind: 'none' } });
  const unknown = { ...flight, to: null };
  assert.deepEqual(M.step(unknown, COMMITTED, T0 + 3 * MIN), {
    flight: null,
    view: { kind: 'none' },
  });
  assert.equal(M.step(flight, COMMITTED, T0 + 3 * MIN).view.result, 'updated');
});

test('B3: one dropped read during the download, then a lost session, claims no restart', () => {
  const steps = run(started(), [DOWNLOADING, unreachable(DOWNLOADING.status), SIGNED_OUT]);
  assert.deepEqual(steps[2].view, { kind: 'sign-in', restarted: false });
  assert.equal(steps[2].flight.told, false);
  assert.equal(
    M.signInNotice(steps[2].flight, T0 + MIN),
    'The Mirror stopped answering for a moment. Sign in to see where the update is.',
  );
  const told = run(started(), [STAGED, unreachable(), SIGNED_OUT])[2];
  assert.equal(M.signInNotice(told.flight, T0 + MIN), M.SIGN_IN_RESTARTED);
});

test('B4: a reload while the Mirror is away shows the restart from the remembered flight alone', () => {
  const flight = run(started(), [STAGED])[0].flight;
  const stored = M.parseFlight(M.serializeFlight(flight), T0 + MIN);
  const view = M.restoredView(stored, T0 + MIN);
  assert.equal(view.kind, 'restarting');
  assert.equal(view.told, true);
  assert.equal(view.since, T0);
  assert.equal(view.to, '0.7.5');
  assert.equal(M.restoredView(stored, T0 + 31 * MIN).kind, 'overdue');
  // Nothing to show for no flight, one that never reached its restart, or Mirror software.
  assert.equal(M.restoredView(null, T0).kind, 'none');
  assert.equal(M.restoredView(started(), T0 + 1000).kind, 'none');
  assert.equal(M.restoredView(M.beginFlight('ui', 'a', 'b', T0), T0).kind, 'none');
  // The first read after the reload fails with no earlier status: still restarting.
  assert.equal(M.step(stored, unreachable(null), T0 + MIN).view.kind, 'restarting');
});

test('B5: an unhealthy first try is the Mirror trying again, and a dropped read keeps saying so', () => {
  const flight = run(started(), [STAGED, unreachable(), TRIAL])[2].flight;
  // The real shape (updates_policy.py): not admitted, state failed, phase rebooting, unhealthy.
  const unhealthy = status({
    admitted: false,
    state: 'failed',
    reason: 'boot_check_pending',
    version: '0.7.5',
    installed: '0.7.5',
    progress: progress('rebooting', { result: 'unhealthy', last_error: 'display did not start' }),
  });
  const first = M.step(flight, unhealthy, T0 + 2 * MIN);
  assert.equal(first.view.kind, 'restarting');
  assert.equal(first.view.retrying, true);
  const words = M.waitText(first.view);
  assert.match(
    words.headline,
    /did not start correctly\. The Mirror is restarting to try it again\./,
  );
  assert.match(words.detail, /goes back to 0\.7\.4 by itself/);
  assert.doesNotMatch(words.headline, /go back|went back/);
  const dropped = M.step(first.flight, unreachable(unhealthy.status), T0 + 2 * MIN + 3000);
  assert.equal(dropped.view.retrying, true, 'a failed read does not forget it');
  const reloaded = M.parseFlight(M.serializeFlight(dropped.flight), T0 + 3 * MIN);
  assert.equal(M.restoredView(reloaded, T0 + 3 * MIN).retrying, true);
  // The same report while the boot is admitted (state rebooting) reads the same way.
  const admitted = status({
    state: 'rebooting',
    version: '0.7.5',
    progress: progress('rebooting', { result: 'unhealthy' }),
  });
  assert.equal(M.step(flight, admitted, T0 + 2 * MIN).view.retrying, true);
  // Only the recorded rollback says the Mirror went back; a healthy retry clears the note.
  assert.equal(M.step(dropped.flight, ROLLED_BACK, T0 + 4 * MIN).view.result, 'went-back');
  assert.equal(M.step(dropped.flight, STAGED, T0 + 4 * MIN).view.retrying, false);
  assert.equal(M.step(dropped.flight, COMMITTED, T0 + 4 * MIN).view.result, 'updated');
});

test('updates paused by a failed safeguard is not a restart, with or without an install in flight', () => {
  // As the walkthrough's paused Mirror reports it: not admitted, failed, phase rebooting, unhealthy.
  const paused = status({
    admitted: false,
    state: 'failed',
    reason: 'update_policy_failed',
    progress: progress('rebooting', {
      result: 'unhealthy',
      last_error: 'scheduled update safeguards failed verification',
      policy_fault: { reason: 'update_policy_failed', detail: 'verification refused' },
    }),
  });
  assert.deepEqual(M.step(null, paused, T0), { flight: null, view: { kind: 'none' } });
  assert.equal(M.step(null, unreachable(paused.status), T0).view.kind, 'none');
  const flight = run(started(), [STAGED, unreachable()])[1].flight;
  assert.deepEqual(M.step(flight, paused, T0 + 3 * MIN), { flight: null, view: { kind: 'none' } });
  // A moving phase alone, under a state that is not a restart, starts nothing either.
  const busy = status({ state: 'failed', progress: progress('staged') });
  assert.equal(M.step(null, busy, T0).flight, null);
});
