// node --experimental-strip-types --test tests/update-autocheck.test.mjs
// The automatic-check decisions are pure TypeScript with no imports, so Node runs them directly.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as M from '../src/views/updates/autoCheck.ts';

const NOW = 1_800_000_000_000;
const HOUR = 3600;
const ui = (fields = {}) => ({
  installed: '0.7.1',
  available: '0.7.1',
  has_update: false,
  can_install: false,
  can_check: true,
  last_check: NOW / 1000 - HOUR,
  state: 'up-to-date',
  progress: null,
  ...fields,
});
const os = (fields = {}) => ({
  layout: 'ab-1',
  admitted: true,
  slot: 'a',
  version: '1.0.0',
  can_check: true,
  can_install: false,
  last_check: NOW / 1000 - HOUR,
  state: 'up-to-date',
  progress: null,
  ...fields,
});
const singleRoot = () =>
  os({
    layout: 'single-root',
    admitted: false,
    can_check: false,
    last_check: null,
    state: 'unavailable',
  });
const moving = (phase, stale = false) => ({ phase, stale });

test('opening the view checks both parts, the display software first', () => {
  assert.deepEqual(M.planAutoChecks({ ui: ui(), os: os() }, NOW, {}), ['ui', 'os']);
  assert.deepEqual(M.planAutoChecks({ ui: ui({ last_check: null }), os: os() }, NOW, {}), [
    'ui',
    'os',
  ]);
});

test('a part checked under five minutes ago is left alone, by the Mirror clock or by this page', () => {
  const recent = NOW / 1000 - 299;
  assert.deepEqual(M.planAutoChecks({ ui: ui({ last_check: recent }), os: os() }, NOW, {}), ['os']);
  assert.deepEqual(M.planAutoChecks({ ui: ui(), os: os({ last_check: recent }) }, NOW, {}), ['ui']);
  assert.deepEqual(
    M.planAutoChecks({ ui: ui({ last_check: NOW / 1000 - 301 }), os: os() }, NOW, {}),
    ['ui', 'os'],
  );
  // A Mirror clock slightly ahead of the browser is still "just checked"; far off is unknown.
  assert.equal(
    M.mayAutoCheck('ui', { ui: ui({ last_check: NOW / 1000 + 120 }), os: os() }, NOW, {}),
    false,
  );
  assert.equal(
    M.mayAutoCheck('ui', { ui: ui({ last_check: NOW / 1000 + 9 * HOUR }), os: os() }, NOW, {}),
    true,
  );
  // This page asked (manually or automatically) four minutes ago: not again, whatever the stamp says.
  assert.deepEqual(M.planAutoChecks({ ui: ui(), os: os() }, NOW, { ui: NOW - 240_000 }), ['os']);
  assert.deepEqual(M.planAutoChecks({ ui: ui(), os: os() }, NOW, { ui: NOW - 301_000 }), [
    'ui',
    'os',
  ]);
});

test('nothing is checked automatically on single-root, when root says no, or during an install', () => {
  assert.deepEqual(M.planAutoChecks({ ui: ui(), os: singleRoot() }, NOW, {}), ['ui']);
  assert.deepEqual(M.planAutoChecks({ ui: ui(), os: os({ admitted: false }) }, NOW, {}), ['ui']);
  assert.deepEqual(
    M.planAutoChecks({ ui: ui({ can_check: false }), os: os({ can_check: false }) }, NOW, {}),
    [],
  );
  assert.deepEqual(M.planAutoChecks({ ui: ui(), os: os({ can_check: undefined }) }, NOW, {}), [
    'ui',
  ]);
  for (const state of ['installing', 'rebooting', 'restart-needed'])
    assert.deepEqual(M.planAutoChecks({ ui: ui(), os: os({ state }) }, NOW, {}), [], state);
  assert.deepEqual(M.planAutoChecks({ ui: ui({ state: 'installing' }), os: os() }, NOW, {}), []);
  for (const phase of ['downloading', 'verifying', 'staged', 'rebooting', 'trial'])
    assert.deepEqual(
      M.planAutoChecks({ ui: ui(), os: os({ progress: moving(phase) }) }, NOW, {}),
      [],
      phase,
    );
  // A stale document nobody is working on does not block a check.
  assert.deepEqual(
    M.planAutoChecks({ ui: ui(), os: os({ progress: moving('downloading', true) }) }, NOW, {}),
    ['ui', 'os'],
  );
});

test('the second part waits for the first check, then starts; an install drops what is waiting', () => {
  const busy = {
    ui: ui({ state: 'checking', can_check: false }),
    os: os({ state: 'busy', can_check: false }),
  };
  assert.deepEqual(M.nextAutoCheck(['ui', 'os'], { ui: ui(), os: os() }, false, NOW, {}), {
    start: 'ui',
    waiting: ['os'],
  });
  assert.deepEqual(M.nextAutoCheck(['os'], busy, true, NOW, { ui: NOW }), {
    start: null,
    waiting: ['os'],
  });
  assert.deepEqual(M.nextAutoCheck(['os'], { ui: ui(), os: os() }, false, NOW, { ui: NOW }), {
    start: 'os',
    waiting: [],
  });
  // Not running and not allowed: it will never start, so it is dropped rather than left waiting.
  assert.deepEqual(
    M.nextAutoCheck(['os'], { ui: ui(), os: os({ can_check: false }) }, false, NOW, {}),
    { start: null, waiting: [] },
  );
  const install = {
    ui: ui({ state: 'installing', can_check: false }),
    os: os({ state: 'busy', can_check: false }),
  };
  assert.deepEqual(M.nextAutoCheck(['os'], install, true, NOW, {}), { start: null, waiting: [] });
  assert.deepEqual(M.nextAutoCheck([], { ui: ui(), os: os() }, false, NOW, {}), {
    start: null,
    waiting: [],
  });
});

test('a check is running when the state or a live document says so', () => {
  assert.equal(M.partChecking(ui({ state: 'checking' })), true);
  assert.equal(M.partChecking(ui({ state: 'busy', progress: moving('checking') })), true);
  assert.equal(
    M.partChecking(ui({ state: 'up-to-date', progress: moving('checking', true) })),
    false,
  );
  assert.equal(M.partChecking(os({ state: 'installing', progress: moving('downloading') })), false);
  assert.equal(M.partChecking(singleRoot()), false);
});

test('paused updates (a safeguard file failed its check) are never checked automatically', () => {
  const paused = (state) =>
    os({ admitted: false, reason: 'update_policy_failed', state, can_check: false });
  for (const state of ['failed', 'rolled-back']) {
    const status = { ui: ui(), os: paused(state) };
    assert.equal(M.mayAutoCheck('os', status, NOW, {}), false, state);
    assert.deepEqual(M.planAutoChecks(status, NOW, {}), ['ui'], state);
    assert.deepEqual(M.nextAutoCheck(['os'], status, false, NOW, {}), { start: null, waiting: [] });
    assert.equal(M.partChecking(status.os), false, state);
  }
  // Even if the row still claimed a check were allowed, a boot that is not admitted is left alone.
  const claimed = { ui: ui(), os: { ...paused('failed'), can_check: true } };
  assert.equal(M.mayAutoCheck('os', claimed, NOW, {}), false);
});
