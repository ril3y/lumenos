#!/usr/bin/env python3
"""Pinned web UI release install tests, plus the legacy Qt client-environment tests."""
import copy
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import struct
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec); loader.exec_module(module)
    return module


PREP = load('ui_prepare', 'image/prepare-ui-release.py')
LAUNCH = load('ui_launch', 'rootfs/overlay/usr/local/sbin/lumenos-ui-launch')
PACKAGES = load('ui_packages', 'image/check-image-packages.py')


import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_release_fixture as FIXTURE  # noqa: E402


class UiRelease(unittest.TestCase):
    """The image installs the pinned web UI release with the updater's verifier."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / 'root'
        self.root.mkdir()
        self.cache = self.base / 'cache'

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, **kw):
        lock = FIXTURE.build(self.cache, **kw)
        return lock, PREP.prepare(lock, self.root, self.cache)

    def test_installs_side_by_side_with_current_link_and_validates(self):
        lock, receipt = self.install()
        self.assertEqual(receipt['version'], '0.1.0')
        self.assertEqual(os.readlink(self.root / 'opt/lumenos/ui/current'), '0.1.0')
        self.assertEqual((self.root / 'opt/lumenos/ui/current/www/index.html').read_bytes(),
                         FIXTURE.FILES['www/index.html'])
        self.assertEqual(receipt['lock_sha256'], PREP.sha(lock))
        self.assertFalse(receipt['hardware_qualified'])
        PREP.validate(self.root, receipt, owner=os.geteuid())

    def test_repository_lock_is_well_formed_and_supported(self):
        release = PREP.check_lock(json.loads((REPO / 'build/locks/lumenos-ui.json').read_text()))
        self.assertEqual(release['tag'], 'v' + release['version'])
        self.assertTrue(release['archive']['url'].startswith('https://github.com/ril3y/lumenos-ui/releases/download/'))

    def test_pin_mismatch_refuses_before_image_mutation(self):
        lock = FIXTURE.build(self.cache)
        archive = next(self.cache.glob('*.tar.gz'))
        archive.write_bytes(archive.read_bytes() + b'x')
        with self.assertRaisesRegex(ValueError, 'does not match the lock'):
            PREP.prepare(lock, self.root, self.cache)
        self.assertFalse(os.path.lexists(self.root / 'opt/lumenos/ui/current'))
        self.assertEqual([p.name for p in (self.root / 'opt/lumenos/ui').iterdir()], [])

    def test_api2_requires_control_before_ui_mutation(self):
        lock=FIXTURE.build(self.cache,platform_api=2)
        with self.assertRaisesRegex(ValueError,'control component'):
            PREP.prepare(lock,self.root,self.cache)
        self.assertFalse((self.root/'opt/lumenos/ui').exists())

    def test_unsupported_platform_api_and_malformed_locks_refused(self):
        lock = json.loads(FIXTURE.build(self.cache, platform_api=3))
        with self.assertRaisesRegex(ValueError, 'platform_api'):
            PREP.check_lock(lock)
        for change in ('http', 'tag', 'schema'):
            bad = json.loads(FIXTURE.build(self.cache))
            if change == 'http':
                bad['release']['archive']['url'] = bad['release']['archive']['url'].replace('https', 'http')
            elif change == 'tag':
                bad['release']['tag'] = 'v9.9.9'
            else:
                bad['schema'] = 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                PREP.check_lock(bad)

    def test_links_traversal_and_unlisted_members_rejected(self):
        link = tarfile.TarInfo('www/link'); link.type = tarfile.SYMTYPE; link.linkname = '/etc/shadow'
        extra = tarfile.TarInfo('www/extra.js'); extra.size = 1
        for members in ([(link, None)], [(extra, b'x')]):
            with self.subTest(member=members[0][0].name):
                lock = FIXTURE.build(self.cache, extra_members=members)
                with self.assertRaises(ValueError):
                    PREP.prepare(lock, self.root, self.cache)
                self.assertFalse(os.path.lexists(self.root / 'opt/lumenos/ui/current'))
        bad = FIXTURE.build(self.cache, files={'../escape': b'x'})
        with self.assertRaises(ValueError):
            PREP.prepare(bad, self.root, self.cache)

    def test_existing_install_is_not_overwritten(self):
        lock, _ = self.install()
        with self.assertRaisesRegex(ValueError, 'overwrite'):
            PREP.prepare(lock, self.root, self.cache)

    def test_validate_catches_tamper_extra_file_link_and_writable(self):
        _, receipt = self.install()
        release = self.root / 'opt/lumenos/ui/0.1.0'
        checks = {
            'tamper': lambda: (release / 'www/app.js').write_bytes(b'evil'),
            'extra': lambda: (release / 'www/extra.js').write_bytes(b'x'),
            'writable': lambda: (release / 'www/index.html').chmod(0o666),
            'link': lambda: ((self.root / 'opt/lumenos/ui/current').unlink(),
                             (self.root / 'opt/lumenos/ui/current').symlink_to('9.9.9')),
        }
        for name, change in checks.items():
            with self.subTest(change=name):
                self.tearDown(); self.setUp()
                _, receipt = self.install()
                release = self.root / 'opt/lumenos/ui/0.1.0'
                change()
                with self.assertRaises(ValueError):
                    PREP.validate(self.root, receipt, owner=os.geteuid())

    def test_network_fetch_is_limited_to_the_two_pinned_urls(self):
        lock = json.loads(FIXTURE.build(self.cache))
        release = PREP.check_lock(lock)
        fetch = PREP.make_fetcher(release, network=lambda url, limit: b'')
        with self.assertRaisesRegex(ValueError, 'outside the lock'):
            fetch('https://example.invalid/other', 10)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            fetch(release['archive']['url'], 10**6)


class UiContracts(unittest.TestCase):
    def test_runtime_uid_socket_and_software_environment(self):
        uid = 1234
        ready = {'uid': uid, 'state': 'ready', 'socket': '/run/user/1234/wayland-lumenos'}
        info = SimpleNamespace(st_uid=uid, st_mode=stat.S_IFDIR | 0o700)
        env = LAUNCH.client_environment(ready, {'QT_QUICK_BACKEND': 'software', 'LIBGL_ALWAYS_SOFTWARE': '1',
                                               'LD_AUDIT':'bad','LD_DEBUG':'all','ETNA_MESA_DEBUG':'bad','DRI_PRIME':'1',
                                               'DISPLAY': ':0', 'HOME': '/home/mirror'}, uid, info)
        self.assertEqual(env['XDG_RUNTIME_DIR'], '/run/user/1234')
        self.assertEqual(env['WAYLAND_DISPLAY'], 'wayland-lumenos')
        self.assertEqual(env['QSG_RHI_BACKEND'], 'opengl')
        self.assertNotIn('QT_QUICK_BACKEND', env); self.assertNotIn('LIBGL_ALWAYS_SOFTWARE', env)
        for key in ('LD_AUDIT','LD_DEBUG','ETNA_MESA_DEBUG','DRI_PRIME'):self.assertNotIn(key,env)
        for bad in [{**ready, 'uid': 1}, {**ready, 'state': 'failed'}, {**ready, 'socket': '/run/user/1000/wayland-0'}]:
            with self.assertRaises(ValueError): LAUNCH.client_environment(bad, {}, uid, info)

    def test_client_refuses_root(self):
        with self.assertRaisesRegex(ValueError, 'unprivileged'):
            LAUNCH.client_environment({'uid': 0, 'state': 'ready'}, {}, 0)

    def test_qt_requirement_is_not_lost_in_reference_intersection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, content in [('ref', 'weston\n'), ('gpu', 'weston\n'),
                                  ('ui', 'qml6-module-qtquick\n'), ('available', 'weston\n')]:
                (root / name).write_text(content)
            args = ['plan', '--reference', str(root / 'ref'), '--required', str(root / 'gpu'),
                    '--required', str(root / 'ui'), '--available', str(root / 'available'), '--output', str(root / 'output')]
            self.assertEqual(PACKAGES.main(args), 1); self.assertFalse((root / 'output').exists())
            (root / 'available').write_text('weston\nqml6-module-qtquick\n')
            self.assertEqual(PACKAGES.main(args), 0)
            self.assertIn('qml6-module-qtquick', (root / 'output').read_text())


if __name__ == '__main__':
    unittest.main()
