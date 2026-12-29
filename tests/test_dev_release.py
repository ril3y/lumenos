"""scripts/dev/dev-release.py: one-command UI developer publish (host only, no network).

A small stand-in for lumenos-ui's release/ tools keeps these tests self-contained; set
LUMENOS_UI_SOURCE to a real lumenos-ui checkout to also run the end-to-end case against it.
"""
import contextlib
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('dev_release', str(REPO / 'scripts/dev/dev-release.py'))
spec = importlib.util.spec_from_loader('dev_release', loader)
DR = importlib.util.module_from_spec(spec)
loader.exec_module(DR)

V1 = '0.7.0-dev.20261228.1'
V2 = '0.7.0-dev.20261228.2'
SERVER = 'https://build.local:8443/'

# Minimal release toolkit with lumenos-ui's CLI: build.py, channel.py --channel dev, sign.sh --dev.
STUB_BUILD = r'''
import argparse, gzip, hashlib, json, pathlib
p = argparse.ArgumentParser(); p.add_argument('--version'); p.add_argument('--out', type=pathlib.Path)
a = p.parse_args(); a.out.mkdir(parents=True, exist_ok=True)
src = pathlib.Path(__file__).resolve().parents[1] / 'content.txt'
arc = gzip.compress(src.read_bytes(), mtime=0); name = 'lumenos-ui-%s.tar.gz' % a.version
(a.out / name).write_bytes(arc)
m = {'schema': 1, 'component': 'ui', 'version': a.version, 'platform_api': 4, 'source_commit': 'a' * 40,
     'archive': {'name': name, 'bytes': len(arc), 'sha256': hashlib.sha256(arc).hexdigest()}, 'files': []}
(a.out / ('lumenos-ui-%s.manifest.json' % a.version)).write_text(json.dumps(m, sort_keys=True) + '\n')
'''
STUB_CHANNEL = r'''
import argparse, hashlib, json, pathlib
p = argparse.ArgumentParser()
for f in ('--channel', '--manifest', '--base-url', '--dev-revision', '--out', '--notes'): p.add_argument(f)
a = p.parse_args(); mp = pathlib.Path(a.manifest); raw = mp.read_bytes(); m = json.loads(raw)
assert a.channel == 'dev'
v = {'schema': 1, 'channel': 'dev', 'component': 'ui', 'version': m['version'], 'platform_api': 4,
     'manifest': {'url': a.base_url + mp.name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()},
     'archive': {'url': a.base_url + m['archive']['name'], 'bytes': m['archive']['bytes'], 'sha256': m['archive']['sha256']},
     'min_interval_hours': 0, 'development': {'schema': 1, 'revision': int(a.dev_revision)}}
pathlib.Path(a.out).write_text(json.dumps(v, indent=1, sort_keys=True) + '\n')
'''
STUB_SIGN = '''#!/bin/sh
set -eu
[ "$1" = --dev ] || exit 9
rm -f "$3.sig"; ssh-keygen -Y sign -q -f "$2" -n lumenos-update-dev "$3"
'''


@unittest.skipUnless(shutil.which('ssh-keygen'), 'ssh-keygen required')
class DevRelease(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.ui = self.tmp / 'ui-src'
        (self.ui / 'release').mkdir(parents=True)
        (self.ui / 'release/build.py').write_text(STUB_BUILD)
        (self.ui / 'release/channel.py').write_text(STUB_CHANNEL)
        (self.ui / 'release/sign.sh').write_text(STUB_SIGN)
        (self.ui / 'content.txt').write_text('face v1\n')
        keys = self.tmp / 'keys'
        keys.mkdir(mode=0o700)
        self.key = self.keygen(keys / 'dev')
        self.official = self.tmp / 'official_signers'
        other = self.keygen(keys / 'release')
        self.official.write_text('lumenos-release namespaces="lumenos-update" '
                                 + ' '.join(Path(str(other) + '.pub').read_text().split()[:2]) + '\n')
        self.dest = self.tmp / 'served'

    def keygen(self, path, kind='ed25519'):
        subprocess.run(['ssh-keygen', '-q', '-t', kind, '-N', '', '-C', 'test', '-f', str(path)], check=True)
        return path

    def release(self, version=V1, revision=1, *extra, key=None, dest=None, signers=None):
        argv = ['ui', '--ui-source', str(self.ui), '--version', version, '--revision', str(revision),
                '--server', SERVER, '--dest', str(dest or self.dest), '--key', str(key or self.key),
                '--stable-signers', str(signers or self.official), *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = DR.main(argv)
        return rc, out.getvalue() + err.getvalue()

    def verify(self, rev_dir, key=None):
        signers = self.tmp / 'verify_signers'
        pub = ' '.join(Path(str(key or self.key) + '.pub').read_text().split()[:2])
        signers.write_text('lumenos-development namespaces="lumenos-update-dev" ' + pub + '\n')
        with (rev_dir / 'channel.json').open('rb') as body:
            return subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signers), '-I', 'lumenos-development',
                                   '-n', 'lumenos-update-dev', '-s', str(rev_dir / 'channel.json.sig')],
                                  stdin=body, capture_output=True).returncode

    def test_one_command_publishes_the_layout(self):
        rc, out = self.release(V1, 1, '--init')
        self.assertEqual(rc, 0, out)
        ui = self.dest / 'ui'
        self.assertEqual((self.dest / '.lumenos-dev-channel').read_bytes(), b'{"schema":1}\n')
        self.assertEqual((ui / 'current').read_text(), '1\n')
        build = ui / 'builds' / V1
        channel = json.loads((ui / 'revisions/1/channel.json').read_bytes())
        manifest = build / f'lumenos-ui-{V1}.manifest.json'
        archive = build / f'lumenos-ui-{V1}.tar.gz'
        self.assertEqual(channel['development'], {'schema': 1, 'revision': 1})
        self.assertEqual(channel['manifest']['url'], f'{SERVER}ui/builds/{V1}/{manifest.name}')
        self.assertEqual(channel['manifest']['sha256'], hashlib.sha256(manifest.read_bytes()).hexdigest())
        self.assertEqual(channel['archive']['sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
        self.assertEqual(self.verify(ui / 'revisions/1'), 0)
        served = sorted(str(p.relative_to(self.dest)) for p in self.dest.rglob('*') if p.is_file())
        self.assertEqual(served, sorted(['.lumenos-dev-channel', 'ui/current', 'ui/revisions/1/channel.json',
                                         'ui/revisions/1/channel.json.sig', f'ui/builds/{V1}/{manifest.name}',
                                         f'ui/builds/{V1}/{archive.name}']), 'no keys, sources or temp files')
        self.assertIn(f'Channel address for the Mirror: {SERVER}ui/channel.json', out)
        self.assertNotIn('PRIVATE KEY', out)

    def test_identical_rerun_is_idempotent_and_changes_need_a_higher_revision(self):
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        before = {p: p.read_bytes() for p in self.dest.rglob('*') if p.is_file()}
        rc, out = self.release(V1, 1)
        self.assertEqual(rc, 0, out)
        self.assertIn('current unchanged', out)
        self.assertEqual(before, {p: p.read_bytes() for p in self.dest.rglob('*') if p.is_file()})
        rc, out = self.release(V2, 1)
        self.assertEqual(rc, 2)
        self.assertIn('already published with different metadata', out)
        self.assertEqual(self.release(V2, 2)[0], 0)
        rc, out = self.release(V1, 1)
        self.assertEqual(rc, 2)
        self.assertIn('lower than the published revision 2', out)

    def test_a_version_is_never_rebuilt_with_different_bytes(self):
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        (self.ui / 'content.txt').write_text('face v1, edited\n')
        rc, out = self.release(V1, 2)
        self.assertEqual(rc, 2)
        self.assertIn('already exists with different or missing files', out)
        self.assertEqual((self.dest / 'ui/current').read_text(), '1\n')
        self.assertEqual(self.release(V2, 2)[0], 0)

    def test_failed_pointer_switch_leaves_the_previous_revision_in_force(self):
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        with patch.object(DR.os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.release(V2, 2)
        ui = self.dest / 'ui'
        self.assertEqual((ui / 'current').read_text(), '1\n')
        self.assertEqual(self.verify(ui / 'revisions/1'), 0, 'previous pair still valid')
        self.assertEqual([p.name for p in ui.iterdir() if p.name.startswith('.')], [], 'no temp left')
        rc, out = self.release(V2, 2)
        self.assertEqual(rc, 0, out)
        self.assertIn('revision kept', out)
        self.assertEqual((ui / 'current').read_text(), '2\n')

    def test_refuses_release_keys_unreadable_signers_and_other_key_types(self):
        same = self.tmp / 'same_signers'
        same.write_text('lumenos-release namespaces="lumenos-update,lumenos-os-update" '
                        + Path(str(self.key) + '.pub').read_text())
        rc, out = self.release(V1, 1, '--init', signers=same)
        self.assertEqual(rc, 2)
        self.assertIn('official release key', out)
        rc, out = self.release(V1, 1, '--init', signers=self.tmp / 'missing')
        self.assertEqual((rc, 'cannot read official signers' in out), (2, True))
        empty = self.tmp / 'empty'
        empty.write_text('# nothing\n')
        self.assertIn('no official release key', self.release(V1, 1, '--init', signers=empty)[1])
        rsa = self.keygen(self.tmp / 'keys/rsa', 'rsa')
        self.assertIn('ed25519', self.release(V1, 1, '--init', key=rsa)[1])
        self.assertFalse(self.dest.exists(), 'nothing written on refusal')

    def test_default_signers_are_this_repos_release_keys(self):
        bodies = DR.stable_key_bodies(DR.STABLE_SIGNERS)
        self.assertTrue(bodies)

    def test_refuses_unsafe_destinations_and_inputs(self):
        foreign = self.tmp / 'foreign'
        foreign.mkdir()
        (foreign / 'notes.txt').write_text('mine')
        rc, out = self.release(V1, 1, '--init', dest=foreign)
        self.assertEqual(rc, 2)
        self.assertEqual(sorted(p.name for p in foreign.iterdir()), ['notes.txt'])
        self.assertIn('pass --init', self.release(V1, 1)[1])
        self.assertIn('key must not be inside', self.release(V1, 1, '--init', dest=self.tmp / 'keys')[1])
        box = self.tmp / 'box'
        shutil.copytree(self.ui, box / 'ui-src')
        self.ui = box / 'ui-src'
        self.assertIn('UI source must not be inside', self.release(V1, 1, '--init', dest=box)[1])
        self.ui = self.tmp / 'ui-src'
        self.assertIn('must not be inside a source tree',
                      self.release(V1, 1, '--init', dest=self.ui / 'served')[1])
        for version in ('0.7.0', '0.7.0-dev.20261340.1', '0.7.0-dev.20261228.0', '0.7.0-rc.1'):
            self.assertEqual(self.release(version, 1, '--init')[0], 2, version)
        for revision in (0, -3, 9007199254740992):
            self.assertEqual(self.release(V1, revision, '--init')[0], 2, revision)
        for server in ('http://build.local/', 'https://build.local/ui/', 'https://build.local',
                       'https://u@build.local/', 'https://build.local/?x', 'https://Build.local/',
                       'https://build.local:0/', 'https://build.local:65536/', 'https://build.local:443/',
                       'https://build.local:08443/', 'https://build.local:/', 'https://build_local/',
                       'https://[0:0::1]/', 'https://build.local/#', 'https://build.local%2f/'):
            with self.subTest(server=server):
                with self.assertRaises(DR.Refused):
                    DR.check_server(server)
        self.assertFalse(self.dest.exists())

    def test_canonical_servers_are_accepted(self):
        for server in ('https://build.local/', 'https://192.168.1.50:8443/', 'https://[::1]:8443/'):
            self.assertEqual(DR.check_server(server), server)

    def test_a_second_publish_while_one_holds_the_lock_is_refused(self):
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        # Interleave deterministically: publisher A takes the lock (as for rev 3), then B (rev 2) tries.
        holder = DR.open_destination(self.dest.absolute(), False)
        try:
            rc, out = self.release(V2, 2)
            self.assertEqual(rc, 2)
            self.assertIn('another publish', out)
        finally:
            holder.close()
        self.assertEqual((self.dest / 'ui/current').read_text(), '1\n')
        self.assertFalse((self.dest / 'ui/revisions/2').exists())
        # A publishes 3; B retried afterwards sees 3 and refuses the regression.
        self.assertEqual(self.release(V2, 3)[0], 0)
        rc, out = self.release(V2, 2)
        self.assertIn('lower than the published revision 3', out)
        self.assertEqual((self.dest / 'ui/current').read_text(), '3\n')

    def test_no_op_and_reuse_check_the_whole_published_set(self):
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        ui = self.dest / 'ui'
        sig = ui / 'revisions/1/channel.json.sig'
        good = sig.read_bytes()
        sig.write_bytes(good.replace(b'A', b'B', 1))
        rc, out = self.release(V1, 1)
        self.assertEqual(rc, 2)
        self.assertIn('does not verify', out)
        sig.unlink()
        self.assertEqual(self.release(V1, 1)[0], 2, 'missing signature is not a no-op')
        sig.write_bytes(good)
        archive = ui / 'builds' / V1 / f'lumenos-ui-{V1}.tar.gz'
        data = archive.read_bytes()
        archive.write_bytes(data + b'x')
        rc, out = self.release(V1, 1)
        self.assertEqual(rc, 2)
        self.assertIn('different or missing files', out)
        archive.unlink()
        self.assertEqual(self.release(V1, 1)[0], 2, 'missing payload is not a no-op')
        self.assertFalse(archive.exists(), 'a no-op never recreates files')
        (ui / 'builds').rename(self.tmp / 'builds-aside')
        self.assertIn('missing although ui/current names it', self.release(V1, 1)[1])
        self.assertFalse((ui / 'builds').exists(), 'a no-op never recreates containers')
        (self.tmp / 'builds-aside').rename(ui / 'builds')
        archive.write_bytes(data)
        self.assertEqual(self.release(V1, 1)[0], 0)
        # An interrupted earlier run left revisions/2 without a valid signature: refused, not reused.
        self.assertEqual(self.release(V2, 2)[0], 0)
        (ui / 'current').write_text('1\n')
        (ui / 'revisions/2/channel.json.sig').write_bytes(good)
        rc, out = self.release(V2, 2)
        self.assertEqual(rc, 2)
        self.assertIn('does not verify', out)
        self.assertEqual((ui / 'current').read_text(), '1\n')

    def test_planted_links_and_foreign_roots_are_never_written_through(self):
        outside = self.tmp / 'outside'
        outside.mkdir()
        (outside / 'keep.txt').write_text('mine')
        before = sorted(p.name for p in outside.iterdir())
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        ui = self.dest / 'ui'
        for name in ('builds', 'revisions'):
            moved = ui / (name + '.real')
            (ui / name).rename(moved)
            (ui / name).symlink_to(outside, target_is_directory=True)
            rc, out = self.release(V2, 2)
            self.assertEqual(rc, 2, out)
            self.assertIn('link', out)
            (ui / name).unlink()
            moved.rename(ui / name)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), before, 'outside tree untouched')
        link = self.tmp / 'served-link'
        link.symlink_to(self.dest, target_is_directory=True)
        rc, out = self.release(V2, 2, dest=link)
        self.assertEqual(rc, 2)
        self.assertIn('must not be a link', out)
        os.chmod(self.dest, 0o777)
        try:
            self.assertIn('not writable by others', self.release(V2, 2)[1])
        finally:
            os.chmod(self.dest, 0o755)
        self.assertEqual((ui / 'current').read_text(), '1\n')
        self.assertEqual(self.release(V2, 2)[0], 0)

    def test_refusals_leave_no_open_descriptors(self):
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        before = len(os.listdir('/proc/self/fd'))
        (self.dest / 'ui/revisions').rename(self.dest / 'ui/revisions.real')
        (self.dest / 'ui/revisions').symlink_to(self.tmp, target_is_directory=True)
        self.assertEqual(self.release(V2, 2)[0], 2)
        (self.dest / 'ui/revisions').unlink()
        (self.dest / 'ui/revisions.real').rename(self.dest / 'ui/revisions')
        (self.ui / 'content.txt').write_text('changed\n')
        self.assertEqual(self.release(V1, 2)[0], 2)          # build refusal after revisions opened
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)

    def test_refuses_a_marker_or_current_that_is_not_ours(self):
        self.assertEqual(self.release(V1, 1, '--init')[0], 0)
        (self.dest / 'ui/current').write_text('01\n')
        self.assertIn('not a revision number', self.release(V2, 2)[1])
        (self.dest / 'ui/current').write_text('1\n')
        (self.dest / '.lumenos-dev-channel').write_text('{"schema":2}\n')
        self.assertIn('marker is not ours', self.release(V2, 2)[1])

    @unittest.skipUnless(os.environ.get('LUMENOS_UI_SOURCE'), 'set LUMENOS_UI_SOURCE to a lumenos-ui checkout')
    def test_end_to_end_with_real_lumenos_ui(self):
        self.ui = Path(os.environ['LUMENOS_UI_SOURCE'])
        rc, out = self.release(V1, 1, '--init')
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.verify(self.dest / 'ui/revisions/1'), 0)


if __name__ == '__main__':
    unittest.main()
