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

test('update tabs mark what needs the owner and open on it first', () => {
  assert.equal(M.updatesTabNote('installing', false), 'working');
  assert.equal(M.updatesTabNote('rebooting', false), 'working');
  assert.equal(M.updatesTabNote('busy', false), undefined, 'waiting on the other update');
  assert.equal(M.updatesTabNote('restart-needed', false), 'needs attention');
  assert.equal(M.updatesTabNote('rolled-back', true), 'needs attention');
  assert.equal(M.updatesTabNote('available', true), 'update');
  assert.equal(M.updatesTabNote('not-checked', true), 'update');
  assert.equal(M.updatesTabNote('up-to-date', false), undefined);
  assert.equal(M.updatesTabNote(undefined, undefined), undefined);
  const quiet = { state: 'up-to-date', has_update: false };
  assert.equal(M.defaultUpdatesTab(quiet, quiet), 'ui');
  assert.equal(M.defaultUpdatesTab(null, null), 'ui');
  assert.equal(M.defaultUpdatesTab(quiet, { state: 'available', has_update: true }), 'os');
  assert.equal(M.defaultUpdatesTab({ state: 'available', has_update: true }, quiet), 'ui');
  assert.equal(M.defaultUpdatesTab({ state: 'available' }, { state: 'restart-needed' }), 'os');
  assert.equal(M.defaultUpdatesTab({ state: 'installing' }, { state: 'available' }), 'ui');
  const offer = { state: 'available', has_update: true };
  assert.equal(M.defaultUpdatesTab(offer, offer), 'os', 'both offer an update: system first');
  assert.equal(
    M.defaultUpdatesTab({ state: 'failed' }, { state: 'rolled-back' }),
    'os',
    'both need attention',
  );
  assert.equal(
    M.defaultUpdatesTab({ state: 'checking' }, { state: 'checking' }),
    'os',
    'both working',
  );
});

test('an unadmitted boot failure overrides the confirming headline', () => {
  assert.equal(M.unadmittedHeadline('failed', 'boot_check_pending'), 'failed');
  assert.equal(M.unadmittedHeadline('unavailable', 'boot_check_pending'), 'confirming');
  assert.equal(M.updatesTabNote('failed', false), 'needs attention');
});
