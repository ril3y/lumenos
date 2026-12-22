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


CONTROL = load('ui_control_component', 'image/prepare-control.py')
WEB = load('ui_web_component', 'image/prepare-web-kiosk.py')
PROFILE = load('ui_image_profile', 'image/check-image-profile.py')


class FakeHelperBuilder:
    """Stands in ONLY for the ARM64 PAM helper ELF/ABI provenance (real builds are covered by
    test_control_image with LS_CONTROL_DIST). Everything else is the real staged component."""
    SOURCE = REPO / 'services/lumenos-control/server/pam-helper.c'
    NEEDED = ['libc.so.6', 'libpam.so.0']

    @staticmethod
    def sha(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    @classmethod
    def elf(cls, path):
        return list(cls.NEEDED)

    @classmethod
    def validate_dist(cls, directory):
        binary = Path(directory) / 'lumenos-control-pam'
        return {'schema': 1, 'source_sha256': cls.sha(cls.SOURCE), 'sha256': cls.sha(binary),
                'bytes': binary.stat().st_size, 'needed': list(cls.NEEDED), 'target_elf_executed': False}


class UiApi3Admission(unittest.TestCase):
    """A real staged import: web component + control overlay from this tree, then the API3 UI lock."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / 'root'; self.cache = base / 'cache'; self.dist = base / 'helper'
        self.root.mkdir(); self.dist.mkdir()
        (self.dist / 'lumenos-control-pam').write_bytes(b'\x7fELF\x02\x01' + bytes(10) + (3).to_bytes(2, 'little') + (183).to_bytes(2, 'little') + bytes(100))
        real = CONTROL.module
        self.patch = mock.patch.object(CONTROL, 'module', lambda name, path: FakeHelperBuilder if 'helper' in name else real(name, path))
        self.patch.start()
        policies = {'prepare-control': CONTROL, 'prepare-web-kiosk': WEB}
        self.policy = mock.patch.object(PREP, 'load_policy', lambda name: policies[name])
        self.policy.start()
        self.lock = FIXTURE.build(self.cache, platform_api=3)

    def tearDown(self):
        self.policy.stop(); self.patch.stop(); self.tmp.cleanup()

    def web(self):
        (self.root / 'home/mirror').mkdir(parents=True)
        zone = self.root / 'usr/share/zoneinfo/America/New_York'
        zone.parent.mkdir(parents=True); zone.write_bytes(b'fixture tzdata')
        return WEB.install(self.root)

    def control(self):
        return CONTROL.install(self.root, self.dist)

    def rewrite(self, name, **change):
        path = self.root / name
        value = json.loads(path.read_text()); value.update(change)
        path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')

    def refused(self, pattern):
        with self.assertRaisesRegex(ValueError, pattern):
            PREP.prepare(self.lock, self.root, self.cache)
        self.assertFalse(os.path.lexists(self.root / 'opt/lumenos/ui/current'))

    def test_face_capable_image_admits_api3_release(self):
        self.web(); control = self.control()
        self.assertEqual((control['platform_api'], control['serves_ui_api']), (4, [2, 3, 4]))
        self.assertIn('usr/local/lib/lumenos-control/face.py', control['files'])
        self.assertEqual(json.loads((self.root / 'usr/share/lumenos/update/platform.json').read_text())['ui_api'], [1, 2, 3, 4])
        receipt = PREP.prepare(self.lock, self.root, self.cache)
        self.assertEqual(receipt['platform_api'], 3)
        self.assertTrue((self.root / 'opt/lumenos/ui/current/www/index.html').is_file())
        self.assertEqual(PROFILE.control_activation(self.root, owner=os.getuid(), policy=CONTROL)['serves_ui_api'], [2, 3, 4])
        self.rewrite('usr/share/lumenos/update/platform.json', ui_api=[1, 2, 3, 4, 5])
        with self.assertRaisesRegex(ValueError, r'declares UI platform_api \[5\]'):
            PROFILE.control_activation(self.root, owner=os.getuid(), policy=CONTROL)

    def test_image_declaring_only_api_1_2_refuses_api3(self):
        self.web(); self.control()
        (self.root / 'usr/share/lumenos/update/platform.json').write_text('{"schema": 1, "ui_api": [1, 2]}\n')
        self.refused(r'platform_api 3 is not supported by this image \[1, 2\]')

    def test_image_without_control_component_refuses_api3(self):
        self.web()
        self.refused('control component receipt missing')

    def test_pre_face_control_component_refuses_api3(self):
        self.web(); self.control()
        self.rewrite(CONTROL.RECEIPT, platform_api=2, serves_ui_api=[2])
        self.refused('control component identity differs')
        with self.assertRaisesRegex(ValueError, 'control component identity differs'):
            PROFILE.control_activation(self.root, owner=os.getuid(), policy=CONTROL)

    def test_web_component_without_face_proxy_refuses_api3(self):
        self.web(); self.control()
        self.rewrite(WEB.RECEIPT, serves_ui_api=[1, 2])
        self.refused('UI API declaration differs')
        self.rewrite(WEB.RECEIPT, serves_ui_api=[1, 2, 3, 4])
        web = self.root / 'usr/local/sbin/lumenos-web'; web.write_bytes(web.read_bytes() + b'# older proxy\n')
        self.refused('installed lumenos-web differs')



class UiApi4Admission(unittest.TestCase):
    """Actual staged import with API4 sources. Only the PAM ELF/ABI is substituted."""
    tearDown=UiApi3Admission.tearDown
    web=UiApi3Admission.web
    control=UiApi3Admission.control
    rewrite=UiApi3Admission.rewrite
    refused=UiApi3Admission.refused

    def setUp(self):
        UiApi3Admission.setUp(self)
        self.lock=FIXTURE.build(self.cache,platform_api=4)

    def test_complete_api4_components_admit_signed_ui(self):
        self.web();control=self.control()
        self.assertEqual(control['platform_api'],4)
        self.assertEqual(control['serves_ui_api'],[2,3,4])
        self.assertEqual(control['face_schemas'],[1,2])
        web=json.loads((self.root/WEB.RECEIPT).read_text())
        self.assertEqual(web['serves_ui_api'],[1,2,3,4]);self.assertEqual(web['face_schemas'],[1,2])
        self.assertEqual(PREP.prepare(self.lock,self.root,self.cache)['platform_api'],4)
        self.assertEqual(PROFILE.control_activation(self.root,owner=os.getuid(),policy=CONTROL)['platform_api'],4)

    def test_api3_platform_refuses_api4_before_ui_writes(self):
        self.web();self.control();self.rewrite('usr/share/lumenos/update/platform.json',ui_api=[1,2,3])
        self.refused(r'platform_api 4 is not supported')

    def test_api4_with_api3_control_or_missing_schema2_receipt_refused(self):
        for change in ({'platform_api':3,'serves_ui_api':[2,3]}, {'face_schemas':[1]}):
            with self.subTest(change=change):
                if not (self.root/CONTROL.RECEIPT).exists():self.web();self.control()
                original=(self.root/CONTROL.RECEIPT).read_bytes()
                self.rewrite(CONTROL.RECEIPT,**change)
                self.refused('control component')
                (self.root/CONTROL.RECEIPT).write_bytes(original)

    def test_api4_with_old_proxy_or_missing_schema2_web_receipt_refused(self):
        self.web();self.control();path=self.root/WEB.RECEIPT;original=path.read_bytes()
        for change in ({'serves_ui_api':[1,2,3]}, {'face_schemas':[1]}):
            with self.subTest(change=change):
                self.rewrite(WEB.RECEIPT,**change);self.refused('web component')
                path.write_bytes(original)
        proxy=self.root/'usr/local/sbin/lumenos-web';proxy.write_bytes(proxy.read_bytes()+b'\n# altered bridge\n')
        self.refused('lumenos-web differs')

    def test_profile_refuses_advertising_api4_with_stale_web_receipt(self):
        self.web();self.control();self.rewrite(WEB.RECEIPT,serves_ui_api=[1,2,3])
        with self.assertRaisesRegex(ValueError,'web component'):
            PROFILE.control_activation(self.root,owner=os.getuid(),policy=CONTROL)

    def test_legacy_ui_versions_remain_admitted_on_api4_image(self):
        parent=self.root.parent
        for api in (1,2,3):
            with self.subTest(api=api):
                self.root=parent/('legacy-'+str(api));self.root.mkdir();self.web();self.control()
                lock=FIXTURE.build(self.cache,platform_api=api)
                self.assertEqual(PREP.prepare(lock,self.root,self.cache)['platform_api'],api)

    def test_old_sources_cannot_construct_api4_receipts(self):
        old=Path(self.tmp.name)/'old-tree'
        face=old/'services/lumenos-control/server/face.py';face.parent.mkdir(parents=True);face.write_text('FACE_SCHEMAS = [1]\n')
        proxy=old/'services/lumenos-kiosk/lumenos-web';proxy.parent.mkdir(parents=True);proxy.write_text('FACE_SCHEMAS = [1]\n')
        with mock.patch.object(CONTROL,'REPO',old),self.assertRaisesRegex(ValueError,'face schemas'):
            self.control()
        with self.assertRaisesRegex(ValueError,'face schemas'):WEB.install(self.root,repo=old)
        self.assertEqual(list(self.root.iterdir()),[])

    def test_capability_source_markers_are_required_before_image_mutation(self):
        old=Path(self.tmp.name)/'old-face.py';old.write_text('FACE_SCHEMAS = [1]\n')
        with self.assertRaisesRegex(ValueError,'face schemas'):
            CONTROL.face_schemas(old)
        old.write_text('FACE_SCHEMAS = [True, 2]\n')
        with self.assertRaises(ValueError):CONTROL.face_schemas(old)
        old.write_text('FACE_SCHEMAS = [1, 2]\n')
        self.assertEqual(CONTROL.face_schemas(old),[1,2])
        with self.assertRaisesRegex(ValueError,'face schemas'):
            WEB.face_schemas(old.with_name('missing.py'))
        self.assertFalse((self.root/'opt/lumenos/ui').exists())


class UiApi4DeliveryReplay(unittest.IsolatedAsyncioTestCase):
    """Replay the staged core over real Unix sockets, with the current test uid only.
    No PAM, systemd, sensor, network peer or device operation is involved.
    """
    setUp=UiApi4Admission.setUp
    tearDown=UiApi4Admission.tearDown
    web=UiApi3Admission.web
    control=UiApi3Admission.control

    async def test_staged_core_negotiates_default_api3_and_explicit_api4(self):
        import aiohttp
        from aiohttp import web
        self.web();self.control()
        runtime=load('staged_api4_delivery',self.root/'usr/local/lib/lumenos-control/runtime.py')
        state=Path(self.tmp.name)/'runtime-state';state.mkdir(mode=0o700)
        core=runtime.Control(state,auth=object(),utc=lambda:2000000000.)
        runner=web.AppRunner(runtime.create_kiosk_app(core,uid=os.getuid()),access_log=None)
        try:
            await runner.setup()
            # A short ephemeral socket path avoids the AF_UNIX length cap when checks set a long TMPDIR.
            with tempfile.TemporaryDirectory(prefix='ls-api4-',dir='/tmp')as sockets:
                path=str(Path(sockets)/'kiosk.sock');await web.UnixSite(runner,path).start()
                async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=path))as client:
                    for query,schema in (('',1),('?schema=2',2)):
                        poll=await client.get('http://localhost/display'+query);self.assertEqual(poll.status,200,await poll.text());feed=await poll.json()
                        reply=await client.get('http://localhost/face'+query);self.assertEqual(reply.status,200,await reply.text());value=await reply.json()
                        self.assertEqual(set(value),{'tag','face','expires_in_ms'});self.assertEqual(value['face']['schema'],schema)
                        self.assertEqual(value['tag'],feed['face_tag']);self.assertIsNone(value['expires_in_ms'])
                        self.assertIn('containers'if schema==1 else 'pages',value['face'])
                    for route in ('/display','/face'):
                        for query in ('?schema=1','?schema=3','?schema=2&schema=1'):
                            reply=await client.get('http://localhost'+route+query);self.assertEqual(reply.status,400,await reply.text())
        finally:
            await runner.cleanup();core.close()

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
        lock = json.loads(FIXTURE.build(self.cache, platform_api=5))
        with self.assertRaisesRegex(ValueError, 'platform_api'):
            PREP.check_lock(lock)
        api3 = json.loads(FIXTURE.build(self.cache, platform_api=3))
        self.assertEqual(PREP.check_lock(api3)['platform_api'], 3)
        with self.assertRaisesRegex(ValueError, r'platform_api 3 is not supported by this image \[1, 2\]'):
            PREP.check_lock(api3, {'schema': 1, 'ui_api': [1, 2]})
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

    def test_api3_without_components_refuses_before_ui_mutation(self):
        with self.assertRaisesRegex(ValueError, 'control component'):
            PREP.prepare(FIXTURE.build(self.cache, platform_api=3), self.root, self.cache)
        self.assertFalse((self.root / 'opt/lumenos/ui').exists())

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
