import assert from 'node:assert/strict';
import test from 'node:test';
import * as M from '../src/views/updates/presentation.ts';

test('an older channel is never called up to date and missing inventory is honest', () => {
  assert.equal(M.offeredVersion('0.6.3', '0.6.1', false), '0.6.1 (older than installed)');
  assert.equal(M.offeredVersion('0.6.3', '0.6.3', false), 'Up to date');
  assert.equal(M.offeredVersion('0.6.3', '0.6.4', true), '0.6.4');
  assert.equal(
    M.offeredVersion('0.6.3', '0.6.4', true, true),
    '0.6.4 (failed earlier; not offered)',
  );
  assert.equal(M.offeredVersion(null, '0.6.4', false), '0.6.4 (installed version not recorded)');
  assert.equal(M.offeredVersion('0.6.3', null, false), null);
});

test('kernel build identity is visible without changing the old component protocol', () => {
  assert.equal(
    M.componentVersion('kernel', '6.18.60-lumenos-cma256-ab1+build.4'),
    '6.18.60-lumenos-cma256-ab1 #4',
  );
  assert.equal(
    M.componentVersion('kernel', '6.18.60-lumenos-cma256-ab1'),
    '6.18.60-lumenos-cma256-ab1',
  );
  assert.equal(M.componentVersion('rootfs', '0.6.3'), '0.6.3');
  assert.equal(M.componentVersion('kernel', null), 'Not recorded');
});

test('a missed final progress report still reconnects, but stale old progress does not', () => {
  assert.equal(M.mayRestart('installing', 'downloading'), true);
  assert.equal(M.mayRestart(undefined, 'verifying'), true);
  assert.equal(M.mayRestart('failed', 'downloading', true), false);
  assert.equal(M.mayRestart('committed', 'committed'), false);
  assert.match(M.reconnectMessage('downloading'), /may be restarting/);
  assert.match(M.reconnectMessage('rebooting'), /is restarting/);
});

test('a refused or unconfirmed restart asks the owner to restart, even on an unconfirmed trial boot', () => {
  const refused = { phase: 'trial', result: 'reboot-refused', this_boot: true };
  assert.equal(M.restartNeeded(refused), true);
  assert.equal(M.restartNeeded({ ...refused, phase: 'staged' }), true);
  assert.equal(
    M.restartNeeded({ ...refused, this_boot: false }),
    false,
    'an earlier boot is not this boot',
  );
  assert.equal(M.restartNeeded({ ...refused, result: 'unhealthy' }), false);
  assert.equal(M.restartNeeded(null), false);
  // A real trial boot is not admitted (boot_check_pending): the refusal still wins the headline.
  assert.equal(M.unadmittedHeadline('restart-needed', 'boot_check_pending'), 'restart-needed');
  assert.equal(M.unadmittedHeadline('unavailable', 'boot_check_pending'), 'confirming');
  assert.equal(M.unadmittedHeadline('unavailable', 'single_root'), 'unavailable');
  assert.equal(M.mayRestart('restart-needed', 'staged'), false, 'nothing is restarting');
  assert.equal(M.mayRestart('restart-needed', 'trial'), false);
});

test('each part says what it needs from the owner', () => {
  assert.equal(M.attentionNote('installing', false), 'working');
  assert.equal(M.attentionNote('rebooting', false), 'working');
  assert.equal(M.attentionNote('busy', false), undefined, 'waiting on the other update');
  assert.equal(M.attentionNote('restart-needed', false), 'needs attention');
  assert.equal(M.attentionNote('rolled-back', true), 'needs attention');
  assert.equal(M.attentionNote('available', true), 'update');
  assert.equal(M.attentionNote('not-checked', true), 'update');
  assert.equal(M.attentionNote('up-to-date', false), undefined);
  assert.equal(M.attentionNote(undefined, undefined), undefined);
});

test('home sums both parts up in one line, the most urgent first', () => {
  const quiet = { state: 'up-to-date', has_update: false, last_check: 1 };
  const offer = (v) => ({ state: 'available', has_update: true, available: v });
  assert.deepEqual(M.updatesSummary(quiet, quiet), { text: 'Up to date', note: undefined });
  assert.equal(M.updatesSummary(quiet, offer('0.7.2')).text, '0.7.2 available');
  assert.equal(M.updatesSummary(offer('0.4.1'), offer('0.7.2')).text, '2 updates available');
  assert.equal(M.updatesSummary(offer('0.4.1'), { state: 'installing' }).text, 'Updating…');
  assert.equal(M.updatesSummary(quiet, { state: 'rolled-back' }).text, 'Needs attention');
  assert.equal(
    M.updatesSummary(quiet, { state: 'not-checked', last_check: null }).text,
    'Not checked yet',
  );
  assert.equal(
    M.updatesSummary(quiet, { state: 'unavailable', has_update: false }).text,
    'Up to date',
    'a single-system layout offers nothing to check',
  );
  const bad = { ...offer('1.1.0'), state: 'up-to-date', progress: { known_bad: true } };
  assert.equal(
    M.updatesSummary(quiet, bad).text,
    'Waiting for a newer release',
    'a release that failed earlier is not offered',
  );
});

test('moving steps and install layouts read plainly', () => {
  assert.equal(M.isMoving({ phase: 'downloading', stale: false }), true);
  assert.equal(M.isMoving({ phase: 'downloading', stale: true }), false);
  assert.equal(M.isMoving({ phase: 'committed', stale: false }), false);
  assert.equal(M.isMoving(null), false);
  assert.equal(M.layoutText('ab-1', 'b'), 'A/B · running slot B');
  assert.equal(M.layoutText('single-root', null), 'Single system');
  assert.equal(M.layoutText(undefined, null), 'Unknown');
});

test('an unadmitted boot failure overrides the confirming headline', () => {
  assert.equal(M.unadmittedHeadline('failed', 'boot_check_pending'), 'failed');
  assert.equal(M.unadmittedHeadline('unavailable', 'boot_check_pending'), 'confirming');
  assert.equal(M.attentionNote('failed', false), 'needs attention');
});
