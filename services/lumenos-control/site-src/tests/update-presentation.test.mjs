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
