// node --experimental-strip-types --test tests/update-settings.test.mjs
// The update settings model is pure TypeScript with no imports, so Node runs it directly.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as M from '../src/views/updates/settings/model.ts';

const PEM =
  '-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIUQ0FUZXN0\nQ0FUZXN0==\n-----END CERTIFICATE-----\n';
const KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGVxYW1wbGVrZXlleGFtcGxla2V5ZXhhbXBsZWtleQ';
const HEX = 'ab'.repeat(32);
const endpoint = {
  url: 'https://build.local:8443/os/channel.json',
  key: KEY,
  ca: { pem: PEM, sha256: HEX },
};
const origin = {
  component: 'os',
  version: '0.7.0-dev.3',
  role: 'developer',
  namespace: 'lumenos-os-update-dev',
  signer: 'SHA256:abc',
  raw_sha256: HEX,
  revision: 3,
  source_id: HEX,
  policy_revision: 2,
};

function doc(over = {}) {
  return {
    schema: 1,
    automatic: {
      revision: 0,
      components: {
        ui: { auto_install: false, install_hours: '02-05' },
        os: { auto_install: false, install_hours: '' },
      },
    },
    developer: { schema: 1, revision: 0, enabled: false, components: { ui: null, os: null } },
    fingerprints: { ui: null, os: null },
    installed_origin: { ui: null, os: null },
    ...over,
  };
}

test('accepts exactly the contract document', () => {
  const s = M.parseSettings(doc());
  assert.ok(s);
  assert.equal(s.automatic.components.ui.install_hours, '02-05');
  const full = M.parseSettings(
    doc({
      developer: { schema: 1, revision: 4, enabled: true, components: { ui: null, os: endpoint } },
      fingerprints: { ui: null, os: { key: 'SHA256:k', ca: HEX } },
      installed_origin: { ui: null, os: origin },
    }),
  );
  assert.ok(full);
  assert.deepEqual(full.developer.components.os, endpoint);
});

test('refuses extra, missing or mistyped fields', () => {
  const bad = [
    null,
    [],
    doc({ schema: 2 }),
    { ...doc(), extra: 1 },
    doc({ automatic: { revision: -1, components: doc().automatic.components } }),
    doc({
      automatic: {
        revision: 0,
        components: {
          ui: { auto_install: 'yes', install_hours: '' },
          os: { auto_install: false, install_hours: '' },
        },
      },
    }),
    doc({ developer: { schema: 1, revision: 0, enabled: false, components: { ui: null } } }),
    doc({
      developer: {
        schema: 1,
        revision: 0,
        enabled: false,
        components: { ui: null, os: { ...endpoint, http: true } },
      },
    }),
    doc({ fingerprints: { ui: { key: 'k' }, os: null } }),
    doc({ installed_origin: { ui: null, os: { ...origin, revision: 1.5 } } }),
  ];
  for (const v of bad) assert.equal(M.parseSettings(v), null, JSON.stringify(v));
});

test('badge shows while selected and while a developer build stays installed after Off', () => {
  const on = M.parseSettings(
    doc({
      developer: { schema: 1, revision: 1, enabled: true, components: { ui: null, os: endpoint } },
    }),
  );
  assert.deepEqual(M.badgeComponents(on), ['os']);
  assert.equal(M.developerSelected(on, 'os'), true);
  assert.equal(M.developerSelected(on, 'ui'), false);
  const off = M.parseSettings(doc({ installed_origin: { ui: null, os: origin } }));
  assert.deepEqual(M.badgeComponents(off), ['os']);
  assert.equal(M.developerSelected(off, 'os'), false);
  const disabledWithServer = M.parseSettings(
    doc({
      developer: { schema: 1, revision: 1, enabled: false, components: { ui: endpoint, os: null } },
    }),
  );
  assert.deepEqual(M.badgeComponents(disabledWithServer), []);
  const stable = M.parseSettings(
    doc({ installed_origin: { ui: null, os: { ...origin, role: 'stable' } } }),
  );
  assert.deepEqual(M.badgeComponents(stable), []);
});

test('install hours: empty or strict HH-HH', () => {
  for (const ok of ['', '00-23', '02-05', '23-01']) assert.equal(M.hoursProblem(ok), '', ok);
  for (const bad of ['2-5', '24-01', '02-5', '02:05', ' 02-05', '02-05-06', 'any'])
    assert.notEqual(M.hoursProblem(bad), '', bad);
  assert.equal(M.hoursText(''), 'Any time');
  assert.equal(M.hoursText('02-05'), '02:00 to 05:00');
});

test('endpoint drafts: https only, one certificate, normalized key and digest', () => {
  const good = {
    url: ' https://build.local:8443/c.json ',
    key: KEY + ' riley@build\n',
    pem: PEM.replace(/\n/g, '\r\n'),
    sha256: HEX.toUpperCase().match(/../g).join(':'),
  };
  assert.deepEqual(M.draftProblems(good), {});
  assert.deepEqual(M.endpointFrom(good), {
    url: 'https://build.local:8443/c.json',
    key: KEY,
    ca: { pem: PEM, sha256: HEX },
  });
  const cases = {
    url: [
      'http://build.local/c.json',
      'https://u:p@build.local/c.json',
      'https://build.local/c.json#x',
      'https://build.local/c.json?a=1',
      'build.local/c.json',
    ],
    key: ['ssh-rsa AAAAB3Nza', '-----BEGIN OPENSSH PRIVATE KEY-----', ''],
    pem: ['', PEM + PEM, 'not a cert'],
    sha256: ['ab', HEX + 'ab', 'zz'.repeat(32)],
  };
  for (const [field, values] of Object.entries(cases))
    for (const v of values)
      assert.ok(M.draftProblems({ ...good, [field]: v })[field], `${field}=${v}`);
});

test('POST bodies carry exactly the contract fields and no fingerprints', () => {
  const a = M.automaticBody('pw', 3, {
    ui: { auto_install: true, install_hours: '' },
    os: { auto_install: false, install_hours: '01-04' },
  });
  assert.deepEqual(Object.keys(a).sort(), ['components', 'expected_revision', 'password']);
  assert.deepEqual(a.components.ui, { auto_install: true, install_hours: '' });
  const d = M.developerBody('pw', 7, true, { ui: null, os: endpoint });
  assert.deepEqual(Object.keys(d).sort(), [
    'components',
    'enabled',
    'expected_revision',
    'password',
  ]);
  assert.deepEqual(Object.keys(d.components.os).sort(), ['ca', 'key', 'url']);
  assert.equal(JSON.stringify(d).includes('fingerprint'), false);
});

test('messages come from the returned document; 409s never claim a save', () => {
  const s = M.parseSettings(
    doc({
      automatic: {
        revision: 5,
        components: {
          ui: { auto_install: true, install_hours: '02-05' },
          os: { auto_install: false, install_hours: '' },
        },
      },
    }),
  );
  assert.match(M.automaticSaved(s), /revision 5/);
  assert.match(M.automaticSaved(s), /display software \(02:00 to 05:00\)/);
  assert.match(M.automaticSaved(M.parseSettings(doc())), /off/);
  const dev = M.parseSettings(
    doc({
      developer: { schema: 1, revision: 9, enabled: true, components: { ui: endpoint, os: null } },
    }),
  );
  assert.match(M.developerSaved(dev), /revision 9.*display software/);
  for (const code of [
    'update_settings_conflict',
    'update_busy',
    'update_developer_manual_only',
    'update_settings_invalid',
  ])
    assert.match(M.refusalText(code), /^Not saved/);
  for (const code of [undefined, 'other', 'settings_revision_changed', 'toString', '__proto__'])
    assert.equal(M.refusalText(code), undefined, String(code));
});

test('a GET that started before a save cannot overwrite the saved document', () => {
  const fence = M.createFence();
  const staleGet = fence.take(); // OnShow / Try again
  const save = fence.take(); // save starts while the GET is still in flight
  assert.equal(fence.isLatest(save), true, 'the POST reply applies');
  assert.equal(fence.isLatest(staleGet), false, 'the late GET reply is dropped');
  const reread = fence.take(); // the save's own re-read after a refusal
  assert.equal(fence.isLatest(save), false);
  assert.equal(fence.isLatest(reread), true);
});

test('refusal follow-up only claims fresh settings when the re-read worked', () => {
  assert.match(M.afterRefusal(true), /now in force/);
  assert.doesNotMatch(M.afterRefusal(false), /now in force|shown/);
  assert.match(M.afterRefusal(false), /Refresh/);
  for (const code of [
    'update_settings_conflict',
    'update_busy',
    'update_developer_manual_only',
    'update_settings_invalid',
  ])
    assert.doesNotMatch(M.refusalText(code), /shown|in force/, code);
});
