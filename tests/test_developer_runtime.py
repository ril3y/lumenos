"""Integrated developer context with real signatures and a private synthetic root."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'services/lumenos-update' / (name + '.py'))
    value = importlib.util.module_from_spec(spec); sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


P, S, T, R = (module(name) for name in
               ['developer_policy', 'developer_store', 'developer_transport', 'developer_runtime'])


def command(*args, data=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True).stdout


def raw(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


class DeveloperContext(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.work.cleanup)
        cls.pki = Path(cls.work.name)
        for name in ['dev', 'stable', 'other']:
            command('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(cls.pki / name))
        cls.dev = ' '.join((cls.pki / 'dev.pub').read_text().split()[:2])
        cls.stable = ' '.join((cls.pki / 'stable.pub').read_text().split()[:2])
        cls.allowed = ('lumenos-release namespaces="lumenos-update,lumenos-os-update" '
                       + cls.stable + ' comment with ssh-ed25519 and an unmatched "\n').encode()
        command('openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes', '-days', '1',
                '-subj', '/CN=Runtime synthetic CA', '-addext', 'basicConstraints=critical,CA:TRUE',
                '-keyout', str(cls.pki / 'ca.key'), '-out', str(cls.pki / 'ca.pem'))
        cls.pem = (cls.pki / 'ca.pem').read_text()
        cls.ca_sha = hashlib.sha256(P.ssl.PEM_cert_to_DER_cert(cls.pem)).hexdigest()

    def setUp(self):
        self.work_root = tempfile.TemporaryDirectory(); self.addCleanup(self.work_root.cleanup)
        self.root = Path(self.work_root.name); self.root.chmod(0o700)
        for name in ['etc', 'var', 'var/lib']:
            (self.root / name).mkdir(mode=0o700)
        base = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        self.addCleanup(os.close, base)
        self.store = S.Store(P, base=base, owner=os.geteuid()); self.addCleanup(self.store.close)
        self.endpoint = {'url': 'https://dev.example:8443/dev/ui-dev.json', 'key': self.dev,
                         'ca': {'pem': self.pem, 'sha256': self.ca_sha}}
        self.desired = {'enabled': True, 'components': {'ui': self.endpoint, 'os': None}}
        self.store.save(self.desired, 0)
        self.requests = []
        self.payloads = {}
        self.before_fetch = None
        outer = self

        class Private:
            def __init__(self, policy, endpoint, check):
                parsed = urlsplit(endpoint.url)
                self.origin = parsed.hostname, parsed.port or 443
                self.check = check

            def fetch(self, url, limit, progress=None):
                self.check()
                outer.requests.append(('private', url))
                value = outer.payloads[url]
                if outer.before_fetch: outer.before_fetch()
                self.check()
                if progress: progress(len(value))
                return value

        self.transport = types.SimpleNamespace(Verifier=T.Verifier, HttpsTransport=Private)

    def stable_fetch(self, url, limit, progress=None):
        self.requests.append(('stable', url))
        return self.payloads[url]

    def context(self):
        return R.Context(P, self.store, self.transport, 'ui',
                         'https://stable.example/ui-stable.json', self.allowed, self.stable_fetch)

    def metadata(self, revision=1, sequence=1):
        return {'schema': 1, 'component': 'ui', 'channel': 'dev',
                'version': '0.6.4-dev.20261228.' + str(sequence),
                'development': {'schema': 1, 'revision': revision}}

    def signature(self, body, key='dev', namespace='lumenos-update-dev'):
        return command('ssh-keygen', '-Y', 'sign', '-n', namespace,
                       '-f', str(self.pki / key), data=body)

    def test_full_signature_policy_floor_and_origin_sequence(self):
        ctx = self.context(); body = raw(self.metadata()); sig = self.signature(body)
        self.payloads[ctx.url] = body; self.payloads[ctx.url + '.sig'] = sig
        self.assertEqual(ctx.fetch(ctx.url, 65536), body)
        self.assertEqual(ctx.fetch(ctx.url + '.sig', 16384), sig)
        identity = ctx.verify(body, sig)
        self.assertTrue(ctx.manual_only)
        self.assertRaises(R.DeveloperError, ctx.origin)
        ctx.accept()
        self.assertEqual(ctx.origin()['signer'], P.public_key(self.dev).fingerprint)
        self.assertEqual(ctx.origin()['role'], 'developer')
        self.assertNotIn('pem', ctx.origin())
        self.assertEqual(ctx.floors.get(identity.source_id),
                         P.Floor(identity.source_id, 1, hashlib.sha256(body).hexdigest()))
        path = self.root / 'var/lib/lumenos-update/developer-floors.json'
        self.assertEqual(path.stat().st_mode & 0o7777, 0o600)
        url = 'https://dev.example:8443/dev/build/archive.tar.gz'
        self.payloads[url] = b'payload'
        self.assertEqual(ctx.fetch(url, 1024), b'payload')

    def test_schema_acceptance_required_and_failed_context_never_revives(self):
        body = raw(self.metadata()); ctx = self.context()
        ctx.verify(body, self.signature(body))
        with self.assertRaisesRegex(R.DeveloperError, 'full channel acceptance'):
            ctx.fetch('https://dev.example:8443/dev/archive', 10)
        self.assertTrue(ctx.failed)
        self.assertRaisesRegex(R.DeveloperError, 'invalidated', ctx.accept)
        self.assertFalse((self.root / 'var/lib/lumenos-update/developer-floors.json').exists())

    def test_private_stream_policy_change_invalidates_before_staging(self):
        ctx = self.context()
        body = raw({'schema': 1, 'component': 'ui', 'channel': 'dev',
                    'version': '0.4.0-dev.20261228.1', 'development': {'schema': 1, 'revision': 3}})
        # All signatures here are real; only the bounded stream is synthetic.
        signature = self.signature(body, 'dev', 'lumenos-update-dev')
        ctx.verify(body, signature); ctx.accept()
        def chunks(url, limit):
            yield b'first'
            desired = dict(self.desired); desired['enabled'] = False
            self.store.save(desired, self.store.load().policy.revision)
            yield b'last'
        ctx.private.chunks = chunks
        with self.assertRaises(S.StoreError):
            list(ctx.chunks('https://dev.example:8443/dev/payload', 100,
                            lambda url: (_ for _ in () )))
        self.assertTrue(ctx.failed)
        with self.assertRaises(R.DeveloperError): ctx.origin()

    def test_bad_signature_and_cross_role_refuse_without_floors_or_fallback(self):
        body = raw(self.metadata())
        for signature in [self.signature(body, 'other'),
                          self.signature(body, 'dev', 'lumenos-os-update-dev'),
                          self.signature(body, 'stable', 'lumenos-update')]:
            ctx = self.context()
            self.assertRaises(T.DeveloperError, ctx.verify, body, signature)
            self.assertTrue(ctx.failed)
            self.assertRaises(R.DeveloperError, ctx.fetch, ctx.url, 65536)
        self.assertEqual(self.requests, [])
        self.assertFalse((self.root / 'var/lib/lumenos-update/developer-floors.json').exists())

    def test_replay_floor_survives_policy_toggle_and_same_revision_different_bytes(self):
        body = raw(self.metadata(2, 2)); ctx = self.context()
        identity = ctx.verify(body, self.signature(body)); ctx.accept()
        disabled = dict(self.desired, enabled=False)
        self.store.save(disabled, 1); self.store.save(self.desired, 2)
        old = raw(self.metadata(1, 1)); again = self.context()
        self.assertRaises(P.PolicyError, again.verify, old, self.signature(old))
        changed = raw(dict(self.metadata(2, 2), notes={'title': 'different bytes', 'items': []}))
        self.assertRaises(P.PolicyError, self.context().verify, changed, self.signature(changed))
        identical = self.context(); identical.verify(body, self.signature(body)); identical.accept()
        self.assertEqual(identical.floors.get(identity.source_id).revision, 2)

    def test_same_publisher_url_move_cannot_reset_accepted_revision(self):
        body=raw(self.metadata(5,5));ctx=self.context()
        identity=ctx.verify(body,self.signature(body));ctx.accept()
        changed=dict(self.desired,components=dict(self.desired['components']))
        changed['components']['ui']=dict(self.desired['components']['ui'],url='https://new.example/dev/ui.json')
        self.store.save(changed,1)
        moved=self.context();old=raw(self.metadata(1,1))
        with self.assertRaisesRegex(P.PolicyError,'backwards'):moved.verify(old,self.signature(old))
        same=self.context();self.assertEqual(same.verify(body,self.signature(body)).source_id,identity.source_id)
        same.accept()

    def test_off_selection_does_not_require_dormant_tls_or_reserved_role_compatibility(self):
        from unittest.mock import patch
        self.store.save(dict(self.desired,enabled=False),1)
        stable=raw({'schema':1,'component':'ui','channel':'stable','version':'0.4.0'})
        with patch.object(P.ssl,'SSLContext',side_effect=P.ssl.SSLError('synthetic TLS incompatibility')):
            ctx=self.context();ctx.verify(stable,self.signature(stable,'stable','lumenos-update'));ctx.accept()
            # Every save, including a disabled proposal, still validates its credentials.
            with self.assertRaises(P.PolicyError):self.store.save(dict(self.desired,enabled=False),2)
        rotated=('lumenos-release namespaces="lumenos-update,lumenos-os-update" '+self.dev+'\n').encode()
        ctx=R.Context(P,self.store,self.transport,'ui','https://stable.example/ui-stable.json',rotated,self.stable_fetch)
        ctx.verify(stable,self.signature(stable,'dev','lumenos-update'));ctx.accept()
        with self.assertRaises(P.PolicyError):self.store.save(self.desired,2,(P.public_key(self.dev).fingerprint,))

    def test_off_rejects_dev_but_accepts_stable_and_mirrored_stable_keeps_stable_role(self):
        body = raw({'schema': 1, 'component': 'ui', 'channel': 'stable', 'version': '0.6.4'})
        sig = self.signature(body, 'stable', 'lumenos-update')
        mirrored = self.context(); mirrored.verify(body, sig); mirrored.accept()
        url = 'https://stable.example/build/archive'; self.payloads[url] = b'stable'
        self.assertEqual(mirrored.fetch(url, 1024), b'stable')
        self.assertEqual(self.requests[-1][0], 'stable')
        self.store.save(dict(self.desired, enabled=False), 1)
        ordinary = self.context(); self.assertFalse(ordinary.manual_only)
        ordinary.verify(body, sig); ordinary.accept()
        self.assertEqual(ordinary.origin()['role'], 'stable')
        dev = raw(self.metadata())
        self.assertRaises(P.PolicyError, self.context().verify, dev, self.signature(dev))

    def test_policy_replacement_during_fetch_invalidates_even_after_old_bytes_return(self):
        ctx = self.context(); body = raw(self.metadata()); self.payloads[ctx.url] = body
        path = self.root / 'etc/lumenos/developer.json'; original = path.read_bytes()
        self.before_fetch = lambda: self.store.save(dict(self.desired, enabled=False), 1)
        self.assertRaises(S.StoreError, ctx.fetch, ctx.url, 65536)
        path.write_bytes(original); path.chmod(0o600)
        self.before_fetch = None
        self.assertRaisesRegex(R.DeveloperError, 'invalidated', ctx.verify, body, self.signature(body))

    def test_stable_key_cannot_be_reused_and_corrupt_history_cannot_reset_floor(self):
        self.assertEqual(R.stable_fingerprints(P, self.allowed), (P.public_key(self.stable).fingerprint,))
        bad_endpoint = dict(self.endpoint, key=self.stable)
        self.store.save({'enabled': True, 'components': {'ui': bad_endpoint, 'os': None}}, 1)
        self.assertRaises(P.PolicyError, self.context)
        self.store.save(self.desired, 2)
        folder = self.root / 'var/lib/lumenos-update'; folder.mkdir(mode=0o700)
        path = folder / R.FLOOR_NAME; path.write_bytes(b'{"schema":1,"sources":{},"sources":{}}')
        path.chmod(0o600)
        body = raw(self.metadata())
        self.assertRaises(P.PolicyError, self.context().verify, body, self.signature(body))


if __name__ == '__main__':
    unittest.main()
