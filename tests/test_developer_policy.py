"""Developer policy checks only: no network, device, root mutation or deployment."""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'developer_policy', ROOT / 'services/lumenos-update/developer_policy.py')
P = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = P
SPEC.loader.exec_module(P)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def key(byte):
    return 'ssh-ed25519 ' + base64.b64encode(
        b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes([byte]) * 32).decode()


class DeveloperPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        folder = Path(cls.work.name)
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes',
                        '-subj', '/CN=LumenOS synthetic developer CA', '-days', '1',
                        '-addext', 'basicConstraints=critical,CA:TRUE',
                        '-keyout', str(folder / 'ca.key'), '-out', str(folder / 'ca.pem')],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        cls.pem = (folder / 'ca.pem').read_text()
        cls.ca_sha = hashlib.sha256(P.ssl.PEM_cert_to_DER_cert(cls.pem)).hexdigest()
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes',
                        '-subj', '/CN=LumenOS synthetic developer leaf', '-days', '1',
                        '-addext', 'basicConstraints=critical,CA:FALSE',
                        '-keyout', str(folder / 'leaf.key'), '-out', str(folder / 'leaf.pem')],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        cls.leaf = (folder / 'leaf.pem').read_text()
        cls.key = key(1)
        cls.fp = P.public_key(cls.key).fingerprint

    def config(self, enabled=True):
        return {'schema': 1, 'revision': 1, 'enabled': enabled, 'components': {
            'ui': {'url': 'https://dev.example:8443/ui-dev.json', 'key': self.key,
                   'ca': {'pem': self.pem, 'sha256': self.ca_sha}}, 'os': None}}

    def selection(self, enabled=True):
        return P.parse_policy(encoded(self.config(enabled))).select(
            'ui', 'https://example.test/ui-stable.json')

    def metadata(self, revision=1):
        return {'schema': 1, 'channel': 'dev', 'component': 'ui',
                'version': '0.6.4-dev.20261228.1',
                'development': {'schema': 1, 'revision': revision}}

    def admit(self, body=None, selection=None, role='developer', signer=None, floor=None):
        return P.admit_verified_metadata(encoded(body or self.metadata()),
                                        selection or self.selection(), role,
                                        signer or self.fp, floor)

    def test_missing_policy_defaults_off_and_cannot_select_dev(self):
        selected = P.off().select('ui', 'https://example.test/ui-stable.json')
        self.assertEqual(selected.url, 'https://example.test/ui-stable.json')
        self.assertEqual(selected.policy_revision, 0)
        self.assertFalse(selected.manual_only)
        self.assertEqual(selected.role_for_version('0.6.3'), 'stable')
        with self.assertRaises(P.PolicyError):
            selected.role_for_version('0.6.4-dev.20261228.1')

    def test_stable_transport_keeps_legacy_https_url_spelling(self):
        url='https://EXAMPLE.test/releases/v0.4.0%2Bfork/ui.json?token=public-test'
        self.assertEqual(P.off().select('ui',url).url,url)
        for bad in ('http://example.test/ui.json','https://example.test/\ninvalid'):
            with self.assertRaises(P.PolicyError):P.off().select('ui',bad)

    def test_off_keeps_dormant_settings_but_selects_only_stable(self):
        policy = P.parse_policy(encoded(self.config(False)))
        self.assertIsNotNone(policy.endpoints[0])
        selected = policy.select('ui', 'https://example.test/ui-stable.json')
        self.assertIsNone(selected.endpoint)
        self.assertFalse(selected.manual_only)
        self.assertRaises(P.PolicyError, selected.role_for_version, '0.6.4-dev.20261228.1')

    def test_component_scope_and_separate_namespace(self):
        policy = P.parse_policy(encoded(self.config()))
        self.assertTrue(policy.select('ui', 'https://example.test/ui.json').manual_only)
        self.assertFalse(policy.select('os', 'https://example.test/os.json').manual_only)
        value = self.admit()
        self.assertEqual(value.namespace, 'lumenos-update-dev')
        self.assertEqual(value.signer, self.fp)
        self.assertEqual(value.policy_revision, 1)
        line = policy.endpoints[0].key.allowed_signers('ui')
        self.assertTrue(line.startswith(b'lumenos-development namespaces="lumenos-update-dev" '))
        self.assertNotEqual(line, policy.endpoints[0].key.allowed_signers('os'))
        wrong = self.metadata(); wrong['component'] = 'os'
        self.assertRaises(P.PolicyError, self.admit, wrong)

    def test_policy_is_bounded_exact_duplicate_free_and_nonfinite_free(self):
        for raw in [b'', b' ' * (P.MAX_POLICY + 1), b'\xff', b'[]',
                    b'{"schema":1,"schema":1}', b'{"x":NaN}', b'{"x":Infinity}']:
            with self.subTest(raw=raw[:30]), self.assertRaises(P.PolicyError):
                P.parse_policy(raw)
        for field, value in [('schema', True), ('schema', 2), ('revision', True),
                             ('revision', 0), ('revision', 1.0), ('revision', P.MAX_REVISION + 1),
                             ('enabled', 1), ('components', []), ('extra', False)]:
            bad = self.config(); bad[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(P.PolicyError):
                P.parse_policy(encoded(bad))
        bad = self.config(); del bad['components']['os']
        self.assertRaises(P.PolicyError, P.parse_policy, encoded(bad))
        bad = self.config(); bad['components']['ui']['extra'] = True
        self.assertRaises(P.PolicyError, P.parse_policy, encoded(bad))
        bad = self.config(False); bad['components']['ui']['url'] = 'http://example.test/x'
        self.assertRaises(P.PolicyError, P.parse_policy, encoded(bad))

    def test_developer_versions_are_strict_real_dates_and_numerically_ordered(self):
        for good in ['0.6.4-dev.20261228.1', '1.0.0-dev.20240229.10']:
            self.assertTrue(P.version(good)[0])
        for bad in ['01.6.4', '0.6.4-dev.20260229.1', '0.6.4-dev.20261301.1',
                    '0.6.4-dev.20261228.0', '0.6.4-dev.20261228.01', '0.6.4-dev.20261228',
                    '0.6.4-dev.20261228.1.extra', '0.6.4-DeV.20261228.1', '0.6.4-devx.1',
                    '0.6.4-alpha.dev.1', '0.6.4-dev.20261228.1+build', '0.6.4-rc.01',
                    '2147483648.0.0', '0.6.4-dev.20261228.' + str(P.MAX_REVISION + 1)]:
            with self.subTest(bad=bad), self.assertRaises(P.PolicyError):
                P.version(bad)
        versions = ['0.6.3', '0.6.4-dev.20261228.1', '0.6.4-dev.20261228.2',
                    '0.6.4-dev.20261228.10', '0.6.4']
        self.assertEqual(versions, sorted(reversed(versions), key=lambda v: P.version(v)[1]))
        self.assertFalse(P.version('0.6.4-beta.1')[0])

    def test_https_urls_have_no_credentials_query_escape_or_ambiguous_paths(self):
        for good in ['https://192.168.1.50:8443/ui-dev.json',
                     'https://dev.example/ui-dev.json', 'https://[fd00::1]:8443/ui.json']:
            self.assertEqual(P.https_url(good), good)
        self.assertEqual(P.https_url('https://dev.example:443/ui.json'),
                         'https://dev.example/ui.json')
        for bad in ['http://192.168.1.50/ui.json', 'HTTPS://dev.example/x', 'file:///etc/shadow',
                    'https://user:secret@dev.example/x', 'https://dev.example/x?q=1',
                    'https://dev.example/x#frag', 'https://dev.example/a/../x',
                    'https://dev.example/a//x', 'https://dev.example/%2e%2e/x',
                    'https://dev.example/%2Fx', 'https://dev.example/a\\b',
                    'https://dev.example/a\nb', 'https://DEV.example/x',
                    'https://dev.example:000443/x', 'https://dev.example:0/x',
                    'https://dev.example./x', 'https://dev.example/', 'https://dev.example:65536/x']:
            with self.subTest(bad=bad), self.assertRaises(P.PolicyError):
                P.https_url(bad)

    def test_keys_are_plain_canonical_ed25519_and_not_stable_signers(self):
        parsed = P.public_key(self.key)
        self.assertEqual(parsed.fingerprint, self.fp)
        for bad in [self.key + ' comment', self.key + '\n', 'cert-authority ' + self.key,
                    self.key.replace('ssh-ed25519', 'ssh-rsa'), self.key + '=',
                    key(0), 'ssh-ed25519 !!!', self.key.replace(' ', '  ')]:
            with self.subTest(bad=bad[:30]), self.assertRaises(P.PolicyError):
                P.public_key(bad)
        self.assertRaises(P.PolicyError, P.public_key, self.key, [self.fp])
        official = (ROOT / 'services/lumenos-update/allowed_signers').read_text().splitlines()[0].split()
        start = official.index('ssh-ed25519')
        official_key = ' '.join(official[start:start + 2])
        with self.assertRaisesRegex(P.PolicyError, 'stable signing key'):
            P.public_key(official_key)

    def test_ca_is_actual_single_ca_certificate_with_measured_fingerprint(self):
        parsed = P.certificate_authority({'pem': self.pem, 'sha256': self.ca_sha})
        self.assertEqual(parsed.sha256, self.ca_sha)
        self.assertEqual(P.certificate_authority({'pem': self.pem.replace('\n', '\r\n'),
                                                 'sha256': self.ca_sha}), parsed)
        leaf_sha = hashlib.sha256(P.ssl.PEM_cert_to_DER_cert(self.leaf)).hexdigest()
        with self.assertRaisesRegex(P.PolicyError, 'must be a CA'):
            P.certificate_authority({'pem': self.leaf, 'sha256': leaf_sha})
        for pem, pin in [(self.pem, 'a' * 64), (self.pem + self.pem, self.ca_sha),
                         ('-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n', self.ca_sha),
                         ('-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n', self.ca_sha),
                         (self.pem, self.ca_sha.upper())]:
            with self.subTest(pin=pin), self.assertRaises(P.PolicyError):
                P.certificate_authority({'pem': pem, 'sha256': pin})

    def test_signature_role_and_version_matrix_never_falls_back(self):
        self.admit()
        self.assertRaises(P.PolicyError, self.admit, role='stable')
        self.assertRaises(P.PolicyError, self.admit, signer=P.public_key(key(2)).fingerprint)
        self.assertRaises(P.PolicyError, self.admit, selection=self.selection(False))
        stable = {'schema': 1, 'channel': 'stable', 'component': 'ui', 'version': '0.6.4'}
        result = self.admit(stable, role='stable')
        self.assertEqual(result.namespace, 'lumenos-update')
        self.assertRaises(P.PolicyError, self.admit, stable, role='developer')
        stable['development'] = None
        self.assertRaises(P.PolicyError, self.admit, stable, role='stable')
        malformed = self.metadata(); malformed['channel'] = 'stable'
        self.assertRaises(P.PolicyError, self.admit, malformed)

    def test_revision_floor_is_per_source_and_equal_revision_requires_exact_raw_bytes(self):
        first = self.admit()
        floor = P.Floor(first.source_id, first.revision, first.raw_sha256)
        self.assertEqual(self.admit(floor=floor), first)
        second = self.admit(self.metadata(2), floor=floor)
        self.assertEqual(second.revision, 2)
        future = P.Floor(first.source_id, 2, second.raw_sha256)
        self.assertRaises(P.PolicyError, self.admit, floor=future)
        self.assertRaises(P.PolicyError, P.admit_verified_metadata,
                          json.dumps(self.metadata(), indent=2).encode(), self.selection(),
                          'developer', self.fp, floor)
        self.assertRaises(P.PolicyError, self.admit,
                          floor=P.Floor('a' * 64, 1, first.raw_sha256))
        for invalid in [True, 0, -1, 1.0, P.MAX_REVISION + 1]:
            with self.subTest(invalid=invalid), self.assertRaises(P.PolicyError):
                self.admit(self.metadata(invalid))
        changed = self.config(); changed['revision'] = 9
        selected = P.parse_policy(encoded(changed)).select('ui', 'https://example.test/stable.json')
        # Toggling/reloading policy must not create a new source identity or reset its floor.
        self.assertEqual(self.admit(selection=selected, floor=floor).source_id, first.source_id)


if __name__ == '__main__':
    unittest.main()
