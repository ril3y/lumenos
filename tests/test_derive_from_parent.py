import importlib.machinery
import json
import os
import shutil
import subprocess
import sys
import tempfile
import importlib.util
from pathlib import Path
import stat
import unittest

REPO = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('derive', str(REPO / 'image/derive-from-parent.py'))
spec = importlib.util.spec_from_loader('derive', loader)
DERIVE = importlib.util.module_from_spec(spec); loader.exec_module(DERIVE)

F = stat.S_IFREG | 0o644
D = stat.S_IFDIR | 0o755
L = stat.S_IFLNK | 0o777


def row(mode, **kw):
    return {'mode': mode, 'uid': 0, 'gid': 0, **kw}


class Plan(unittest.TestCase):
    def test_runtime_changes_become_ordered_debugfs_commands(self):
        old = {'etc': row(D), 'etc/a': row(F, sha256='1', bytes=1), 'usr': row(D), 'usr/share': row(D),
               'usr/share/lumenos': row(D), 'usr/share/lumenos/www': row(D),
               'usr/share/lumenos/www/x.js': row(F, sha256='2', bytes=1),
               'home': row(D), 'home/mirror': row(D),
               'home/mirror/lumenos': row(L, link='/usr/share/lumenos/www')}
        new = {k: v for k, v in old.items() if 'www' not in k}
        new['etc/a'] = row(F, sha256='3', bytes=2)
        new['home/mirror/lumenos'] = row(L, link='/opt/lumenos/ui/current/www')
        new['opt'] = row(D); new['opt/lumenos'] = row(D)
        new['opt/lumenos/ui'] = row(D)
        old['opt'] = row(D); old['opt/lumenos'] = row(D)
        removed, changed, commands = DERIVE.debugfs_plan(old, new, '/stage')
        self.assertEqual(removed, ['usr/share/lumenos/www/x.js', 'usr/share/lumenos/www'])
        self.assertEqual(changed, ['etc/a', 'home/mirror/lumenos', 'opt/lumenos/ui'])
        self.assertLess(commands.index('rm "/usr/share/lumenos/www/x.js"'), commands.index('rmdir "/usr/share/lumenos/www"'))
        self.assertIn('write "/stage/etc/a" "/etc/a"', commands)
        self.assertIn('symlink "/home/mirror/lumenos" "/opt/lumenos/ui/current/www"', commands)
        self.assertIn('mkdir "/opt/lumenos/ui"', commands)

    def test_changes_outside_the_runtime_layer_refuse(self):
        old = {'usr': row(D), 'usr/lib': row(D), 'usr/lib/libx.so': row(F, sha256='1', bytes=1)}
        new = dict(old); new['usr/lib/libx.so'] = row(F, sha256='2', bytes=1)
        with self.assertRaisesRegex(ValueError, 'outside the runtime layer'):
            DERIVE.debugfs_plan(old, new, '/stage')
        new = dict(old); del new['usr/lib/libx.so']
        with self.assertRaisesRegex(ValueError, 'outside the runtime layer'):
            DERIVE.debugfs_plan(old, new, '/stage')

    def test_gc520_rebuild_may_change_only_the_receipt(self):
        base = {'opt': row(D), 'opt/lumenos': row(D), 'opt/lumenos/gc520': row(D), 'opt/lumenos/gc520/0.1.0': row(D),
                'opt/lumenos/gc520/0.1.0/component.json': row(F, sha256='1', bytes=1),
                'opt/lumenos/gc520/0.1.0/lib': row(D),
                'opt/lumenos/gc520/0.1.0/lib/liblumenos-gc520.so.1': row(F, sha256='a', bytes=1)}
        allowed = DERIVE.ALLOWED + (DERIVE.GC520_RECEIPT,)
        new = dict(base); new['opt/lumenos/gc520/0.1.0/component.json'] = row(F, sha256='2', bytes=1)
        self.assertEqual(DERIVE.debugfs_plan(base, new, '/s', allowed)[1], ['opt/lumenos/gc520/0.1.0/component.json'])
        with self.assertRaisesRegex(ValueError, 'outside the runtime layer'):
            DERIVE.debugfs_plan(base, new, '/s')   # not allowed without --gc520-dist
        new['opt/lumenos/gc520/0.1.0/lib/liblumenos-gc520.so.1'] = row(F, sha256='b', bytes=1)
        with self.assertRaisesRegex(ValueError, 'outside the runtime layer'):
            DERIVE.debugfs_plan(base, new, '/s', allowed)

    def test_unsafe_path_names_refuse(self):
        old = {'etc': row(D)}
        new = {'etc': row(D), 'etc/a"b': row(F, sha256='1', bytes=1)}
        with self.assertRaisesRegex(ValueError, 'unsupported debugfs path'):
            DERIVE.debugfs_plan(old, new, '/stage')




class DefaultOffLinks(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.wants = self.root / 'etc/systemd/system/multi-user.target.wants'
        self.wants.mkdir(parents=True)

    def test_parent_stale_boot_links_are_pruned_and_others_kept(self):
        for unit in DERIVE.DEFAULT_OFF_UNITS + ('lumenos-web.service', 'ssh.service'):
            (self.wants / unit).symlink_to('/etc/systemd/system/' + unit)
        removed = DERIVE.prune_default_off_links(self.root)
        self.assertEqual(sorted(removed), sorted(DERIVE.DEFAULT_OFF_UNITS))
        self.assertEqual(sorted(p.name for p in self.wants.iterdir()), ['lumenos-web.service', 'ssh.service'])
        self.assertEqual(DERIVE.prune_default_off_links(self.root), [])

    def test_link_target_is_not_followed(self):
        target = self.root / 'etc/systemd/system/lumenos-motion.service'
        target.write_text('[Unit]\n')
        (self.wants / 'lumenos-motion.service').symlink_to(target)
        DERIVE.prune_default_off_links(self.root)
        self.assertTrue(target.exists())

    def test_symlinked_systemd_path_or_directory_entry_refuses(self):
        (self.wants / 'camhub.service').mkdir()
        with self.assertRaisesRegex(ValueError, 'non-link'):
            DERIVE.prune_default_off_links(self.root)
        (self.wants / 'camhub.service').rmdir()
        elsewhere = self.root / 'elsewhere'; elsewhere.mkdir()
        self.wants.rmdir(); self.wants.symlink_to(elsewhere)
        with self.assertRaisesRegex(ValueError, 'symlinked'):
            DERIVE.prune_default_off_links(self.root)

    def test_missing_wants_directory_is_a_no_op(self):
        self.wants.rmdir()
        self.assertEqual(DERIVE.prune_default_off_links(self.root), [])



class RetiredFiles(unittest.TestCase):
    def test_parent_retired_motion_files_are_removed_not_followed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in DERIVE.RETIRED_FILES:
                (root / name).parent.mkdir(parents=True, exist_ok=True); (root / name).write_text('old')
            keep = root / 'usr/local/sbin/lumenos-lightsensor'; keep.write_text('keep')
            self.assertEqual(sorted(DERIVE.remove_retired(root)), sorted(DERIVE.RETIRED_FILES))
            self.assertTrue(keep.exists()); self.assertEqual(DERIVE.remove_retired(root), [])
            target = root / 'outside'; target.write_text('x')
            (root / DERIVE.RETIRED_FILES[1]).symlink_to(target)
            DERIVE.remove_retired(root); self.assertTrue(target.exists())
            (root / DERIVE.RETIRED_FILES[0]).mkdir()
            with self.assertRaisesRegex(ValueError, 'not a file'):
                DERIVE.remove_retired(root)


class RetiredRegistry(unittest.TestCase):
    def test_parent_motion_registry_entry_is_removed_and_canonical_registry_loads(self):
        import importlib.util as iu, json, os, shutil, tempfile
        spec = iu.spec_from_file_location('svc_policy_retire', REPO / 'services/lumenos-control/server/service_policy.py')
        S = iu.module_from_spec(spec); spec.loader.exec_module(S)
        with tempfile.TemporaryDirectory() as folder:
            reg = Path(folder) / 'usr/share/lumenos/services'; reg.mkdir(parents=True)
            for source in (REPO / 'services/lumenos-control/server/services').glob('*.json'):
                shutil.copyfile(source, reg / source.name)
            old = {'schema': 1, 'id': 'motion', 'name': 'Motion sensor', 'unit': 'lumenos-motion.service', 'description': 'old',
                   'uses': ['camera'], 'modes': ['automatic', 'manual', 'off'], 'default': 'off',
                   'requires': ['motion-marker'], 'conflicts': ['presence-cam'], 'logs': False}
            (reg / 'motion.json').write_text(json.dumps(old))
            for p in [reg] + list(reg.iterdir()): p.chmod(0o755 if p.is_dir() else 0o644)
            with self.assertRaises(S.ServiceError):
                S.load_registry(reg, owner=os.getuid(), check_ancestors=False)
            self.assertIn('usr/share/lumenos/services/motion.json', DERIVE.remove_retired(Path(folder)))
            loaded = S.load_registry(reg, owner=os.getuid(), check_ancestors=False)
            self.assertEqual(set(loaded), {'dim', 'lightsensor', 'presence-cam', 'wakeword'})


class DimRestage(unittest.TestCase):
    """An old parent's dim units, receipt and boot links become the canonical staged component."""
    def test_old_parent_unit_and_receipt_become_canonical(self):
        import hashlib, json, os, tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'root'; out = Path(folder) / 'out'; out.mkdir()
            unit = root / 'etc/systemd/system/lumenos-presence-cam.service'
            unit.parent.mkdir(parents=True)
            unit.write_text('[Unit]\nAfter=camhub.service\nConditionPathExists=/etc/lumenos/sensors/enable-presence-cam-prototype\n'
                            '[Service]\nRestart=no\n[Install]\nWantedBy=multi-user.target\n')
            (out / 'dim-component.json').write_text(json.dumps({'schema': 1, 'unit_boot_links': True, 'files': {}}))
            wants = root / 'etc/systemd/system/multi-user.target.wants'; wants.mkdir()
            for name in ('lumenos-dim.service', 'lumenos-presence-cam.service', 'camhub.service'):
                (wants / name).symlink_to('/etc/systemd/system/' + name)
            DERIVE.prune_default_off_links(root)
            DERIVE.restage_dim(root, out)
            receipt = json.loads((out / 'dim-component.json').read_text())
            self.assertIs(receipt['unit_boot_links'], False)
            self.assertEqual(receipt['state'], 'installed-prototype-gated')
            self.assertEqual(receipt['default_activation'], 'skipped-unless-prototype-marker')
            self.assertEqual(set(receipt['files']), set(DERIVE_PREP.FILES))
            for name, record in receipt['files'].items():
                data = (root / name).read_bytes()
                self.assertEqual(record['sha256'], hashlib.sha256(data).hexdigest(), name)
                self.assertEqual(record['bytes'], len(data), name)
                self.assertEqual(stat.S_IMODE((root / name).stat().st_mode), record['mode'], name)
                self.assertEqual(data, (REPO / record['source']).read_bytes(), name)
            text = unit.read_text()
            self.assertIn('Wants=camhub.service', text)
            self.assertIn('ConditionPathExists=/etc/lumenos/sensors/enable-presence-cam-prototype', text)
            self.assertIn('Restart=no', text)
            self.assertEqual(list(wants.iterdir()), [])
            for name in DERIVE.DEFAULT_OFF_UNITS:
                self.assertFalse(os.path.lexists(wants / name))

    def test_dim_component_is_regenerated_not_reused(self):
        self.assertNotIn('dim-component.json', DERIVE.REUSED)
        self.assertTrue('opt/lumenos/dim/lumenos-presence-cam.py'.startswith(DERIVE.ALLOWED))


_prep_loader = importlib.machinery.SourceFileLoader('derive_prep_dim', str(REPO / 'image/prepare-dim.py'))
DERIVE_PREP = importlib.util.module_from_spec(importlib.util.spec_from_loader('derive_prep_dim', _prep_loader)); _prep_loader.exec_module(DERIVE_PREP)



@unittest.skipUnless(all(shutil.which(t) for t in ('fakeroot',)) and Path('/usr/sbin/mkfs.ext4').exists()
                     and Path(DERIVE.DEBUGFS).exists(), 'needs fakeroot and e2fsprogs')
class SpecialModes(unittest.TestCase):
    """debugfs rdump writes only rwx bits; restore_special_modes puts setuid/setgid/sticky back."""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: (os.chmod(self.tmp / 'images', 0o755), shutil.rmtree(self.tmp)))
        src = self.tmp / 'src'
        (src / 'usr/bin').mkdir(parents=True)
        (src / 'var/tmp').mkdir(parents=True)
        for name, mode in (('sudo', 0o4755), ('crontab', 0o2755), ('ls', 0o755)):
            (src / 'usr/bin' / name).write_bytes(name.encode())
            (src / 'usr/bin' / name).chmod(mode)
        (src / 'var/tmp').chmod(0o1777)
        images = self.tmp / 'images'
        images.mkdir()
        self.image = images / 'rootfs.img'
        with open(self.image, 'wb') as f:
            f.truncate(16 << 20)
        subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-d', str(src), str(self.image)], check=True)
        self.sentinel = images / 'rootfs.img.ls-commands'
        self.sentinel.write_text('keep me\n')
        images.chmod(0o555)   # the input artifact's directory is never written
        self.state, self.out = self.tmp / 'state', self.tmp / 'out'
        self.out.mkdir()
        subprocess.run(['fakeroot', '-s', self.state, '--', DERIVE.DEBUGFS, '-R', 'rdump / %s' % self.out,
                        self.image], check=True, capture_output=True)

    def fakeroot(self, *args):
        return subprocess.run(['fakeroot', '-i', self.state, '-s', self.state, '--', sys.executable, '-I',
                               str(REPO / 'image/derive-from-parent.py'), *map(str, args)],
                              capture_output=True, text=True)

    def mode(self, rel):
        return stat.S_IMODE((self.out / rel).lstat().st_mode)

    def test_restores_setuid_setgid_sticky_without_touching_the_image_directory(self):
        self.assertEqual(self.mode('usr/bin/sudo'), 0o755, 'rdump drops setuid (the bug)')
        r = self.fakeroot('_restore_modes', self.out, self.image)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(json.loads(r.stdout)), ['usr/bin/crontab', 'usr/bin/sudo', 'var/tmp'])
        self.assertEqual((self.mode('usr/bin/sudo'), self.mode('usr/bin/crontab'), self.mode('var/tmp')),
                         (0o4755, 0o2755, 0o1777))
        self.assertEqual(self.mode('usr/bin/ls'), 0o755)
        self.assertEqual(self.sentinel.read_text(), 'keep me\n')
        self.assertEqual(sorted(p.name for p in self.image.parent.iterdir()), ['rootfs.img', 'rootfs.img.ls-commands'])

    def test_refuses_an_ordinary_mode_difference(self):
        subprocess.run(['fakeroot', '-i', self.state, '-s', self.state, '--', 'chmod', '0700',
                        self.out / 'usr/bin/ls'], check=True)
        r = self.fakeroot('_restore_modes', self.out, self.image)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('differs from the image', r.stderr)
        mode = lambda rel: int(subprocess.run(['fakeroot', '-i', self.state, '--', 'stat', '-c', '%a',
                                               self.out / rel], capture_output=True, text=True,
                                              check=True).stdout, 8)
        self.assertEqual((mode('usr/bin/crontab'), mode('usr/bin/sudo')), (0o755, 0o755),
                         'a refusal restores nothing')

    def test_refuses_a_tree_difference(self):
        (self.out / 'usr/bin/extra').write_bytes(b'x')
        r = self.fakeroot('_restore_modes', self.out, self.image)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('extracted tree and image listing differ', r.stderr)

if __name__ == '__main__':
    unittest.main()
