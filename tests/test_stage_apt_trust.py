"""image/stage-apt-trust.py: the native-apt trust set is the image root's own bytes."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / 'image' / 'stage-apt-trust.py'
BUILD_IMAGE = REPO / 'image' / 'build-image.sh'

ROOT_KEY = b'-----BEGIN PGP PUBLIC KEY BLOCK-----\nroot keyring bytes\n'
BUILDER_KEY = b'-----BEGIN PGP PUBLIC KEY BLOCK-----\nDIFFERENT builder bytes\n'


def run(root, out):
    return subprocess.run([sys.executable, '-I', str(TOOL), '--root', str(root), '--out', str(out)],
                          capture_output=True, text=True)


class StageAptTrust(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / 'root'
        (self.root / 'etc/apt/trusted.gpg.d').mkdir(parents=True)
        (self.root / 'usr/share/keyrings').mkdir(parents=True)
        (self.root / 'usr/share/keyrings/debian-archive-trixie.asc').write_bytes(ROOT_KEY)
        (self.root / 'etc/apt/sources.list').write_text('deb [check-valid-until=no] http://snapshot.example/debian trixie main\n')
        self.out = self.tmp / 'trust'

    def link(self, name, target):
        os.symlink(target, self.root / 'etc/apt/trusted.gpg.d' / name)

    def test_absolute_link_resolves_inside_root_not_on_builder(self):
        # The same absolute path on the "builder" (here: a decoy tree standing for
        # the host's /usr/share/keyrings) holds different bytes; only root bytes may be used.
        decoy = self.tmp / 'host-keyrings'
        decoy.mkdir()
        (decoy / 'debian-archive-trixie.asc').write_bytes(BUILDER_KEY)
        self.link('debian-archive-trixie.asc', '/usr/share/keyrings/debian-archive-trixie.asc')
        r = run(self.root, self.out)
        self.assertEqual(r.returncode, 0, r.stderr)
        staged = self.out / 'trusted.gpg.d' / 'debian-archive-trixie.asc'
        self.assertFalse(staged.is_symlink())
        self.assertEqual(staged.read_bytes(), ROOT_KEY)
        rec = json.loads(r.stdout)
        self.assertEqual(rec['trusted_parts'][0]['sha256'], hashlib.sha256(ROOT_KEY).hexdigest())
        self.assertEqual(rec['trusted_parts'][0]['resolved_in_root'], '/usr/share/keyrings/debian-archive-trixie.asc')

    def test_relative_link_and_regular_file(self):
        self.link('a.asc', '../../../usr/share/keyrings/debian-archive-trixie.asc')
        (self.root / 'etc/apt/trusted.gpg.d/b.gpg').write_bytes(b'binary keyring')
        r = run(self.root, self.out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.out / 'trusted.gpg.d/a.asc').read_bytes(), ROOT_KEY)
        self.assertEqual((self.out / 'trusted.gpg.d/b.gpg').read_bytes(), b'binary keyring')

    def test_link_cannot_escape_root(self):
        self.link('x.asc', '../../../../../../../../etc/passwd')
        r = run(self.root, self.out)
        # Re-rooted: resolves to ROOT/etc/passwd, which does not exist -> refused, never the host file.
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('dangling', r.stderr)

    def test_dangling_link_refused(self):
        self.link('gone.asc', '/usr/share/keyrings/missing.asc')
        r = run(self.root, self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('dangling', r.stderr)

    def test_link_loop_refused(self):
        self.link('loop.asc', 'loop.asc')
        r = run(self.root, self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('too many symlinks', r.stderr)

    def test_trusted_gpg_copied(self):
        self.link('k.asc', '/usr/share/keyrings/debian-archive-trixie.asc')
        os.symlink('/usr/share/keyrings/debian-archive-trixie.asc', self.root / 'etc/apt/trusted.gpg')
        r = run(self.root, self.out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.out / 'trusted.gpg').read_bytes(), ROOT_KEY)
        self.assertEqual(json.loads(r.stdout)['trusted']['sha256'], hashlib.sha256(ROOT_KEY).hexdigest())

    def test_signed_by_refused(self):
        self.link('k.asc', '/usr/share/keyrings/debian-archive-trixie.asc')
        (self.root / 'etc/apt/sources.list').write_text('deb [signed-by=/usr/share/keyrings/x.gpg] http://e/ trixie main\n')
        r = run(self.root, self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Signed-By', r.stderr)

    def test_no_anchors_refused(self):
        r = run(self.root, self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('no apt trust anchors', r.stderr)

    def test_other_names_ignored_like_apt(self):
        self.link('k.asc', '/usr/share/keyrings/debian-archive-trixie.asc')
        (self.root / 'etc/apt/trusted.gpg.d/README').write_text('not a keyring')
        r = run(self.root, self.out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(p.name for p in (self.out / 'trusted.gpg.d').iterdir()), ['k.asc'])

    def test_nonempty_output_refused(self):
        self.link('k.asc', '/usr/share/keyrings/debian-archive-trixie.asc')
        self.out.mkdir()
        (self.out / 'stale').write_text('x')
        r = run(self.root, self.out)
        self.assertNotEqual(r.returncode, 0)

    @unittest.skipUnless(shutil.which('apt-config'), 'needs apt-config')
    def test_native_apt_options_select_staged_trust(self):
        """The exact options build-image.sh passes make apt read the staged copies, not ROOT/etc/apt."""
        self.link('k.asc', '/usr/share/keyrings/debian-archive-trixie.asc')
        self.assertEqual(run(self.root, self.out).returncode, 0)
        text = BUILD_IMAGE.read_text()
        self.assertIn('-o Dir::Etc::TrustedParts="$WORK/native-apt-trust/trusted.gpg.d"', text)
        self.assertIn('-o Dir::Etc::Trusted="$WORK/native-apt-trust/trusted.gpg"', text)
        self.assertLess(text.index('stage-apt-trust.py'), text.index('apt_network update'))
        r = subprocess.run(['apt-config', '-o', 'Dir=' + str(self.root),
                            '-o', 'Dir::Etc::TrustedParts=' + str(self.out / 'trusted.gpg.d'),
                            '-o', 'Dir::Etc::Trusted=' + str(self.out / 'trusted.gpg'),
                            'shell', 'P', 'Dir::Etc::TrustedParts/d', 'T', 'Dir::Etc::Trusted/f'],
                           capture_output=True, text=True, env={'PATH': os.environ.get('PATH', '/usr/bin:/bin')})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.out / 'trusted.gpg.d'), r.stdout)
        self.assertIn(str(self.out / 'trusted.gpg'), r.stdout)
        self.assertNotIn(str(self.root / 'etc/apt/trusted.gpg.d'), r.stdout)


if __name__ == '__main__':
    unittest.main()
