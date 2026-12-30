"""image/ab/build-slot.py on a small synthetic root: tree, owners and xattrs survive."""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ('fakeroot', 'mksquashfs', 'unsquashfs', 'aarch64-linux-gnu-gcc')
KVER = '6.18.60-lumenos-cma256-ab1'


def have_user_xattrs(path):
    probe = Path(path) / 'x'
    probe.write_text('')
    try:
        os.setxattr(probe, 'user.lumenos-test', b'1')
        return True
    except OSError:
        return False
    finally:
        probe.unlink()


@unittest.skipUnless(all(shutil.which(t) for t in TOOLS) and Path('/usr/sbin/mkfs.ext4').exists()
                     and Path('/usr/sbin/debugfs').exists(), 'needs fakeroot, squashfs-tools, e2fsprogs')
class BuildSlot(unittest.TestCase):
    def test_slot_from_synthetic_root(self):
        tmp = Path(tempfile.mkdtemp())
        if not have_user_xattrs(tmp):
            self.skipTest('no user xattrs on the temp filesystem')
        src = tmp / 'src'
        for d in ('usr/lib/modules/6.18.60-old/kernel', 'usr/local/sbin', 'usr/local/lib/mirror-reboot',
                  'usr/share/lumenos', 'etc', 'sbin-real'):
            (src / d).mkdir(parents=True)
        (src / 'lib').symlink_to('usr/lib')
        (src / 'usr/lib/modules/6.18.60-old/kernel/old.ko').write_bytes(b'old')
        (src / 'usr/local/sbin/mirror-buttond').write_bytes(b'old-buttond')
        (src / 'usr/local/lib/mirror-reboot/mirror_reset_now.ko').write_bytes(b'old-reboot')
        (src / 'etc/fstab').write_text('LABEL=MIRRORROOT / ext4 defaults 0 1\n')
        helper = src / 'usr/local/sbin/helper'
        helper.write_bytes(b'#!/bin/sh\n')
        os.setxattr(helper, 'user.lumenos-test', bytes.fromhex('01000002'))
        # debugfs rdump writes only rwx bits: setuid, setgid and sticky must come back from the inodes.
        (src / 'usr/bin').mkdir(parents=True)
        (src / 'usr/bin/sudo').write_bytes(b'sudo')
        (src / 'usr/bin/sudo').chmod(0o4755)
        (src / 'usr/bin/crontab').write_bytes(b'crontab')
        (src / 'usr/bin/crontab').chmod(0o2755)
        (src / 'var/tmp').mkdir(parents=True)
        (src / 'var/tmp').chmod(0o1777)
        ext4 = tmp / 'rootfs.img'
        with open(ext4, 'wb') as f:
            f.truncate(64 << 20)
        subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-d', str(src), str(ext4)], check=True)
        kdist = tmp / 'kdist'
        (kdist / 'modules/lib/modules' / KVER / 'extra').mkdir(parents=True)
        (kdist / 'modules/lib/modules' / KVER / 'extra/mirror_reset_now.ko').write_bytes(b'new-reboot')
        (kdist / 'modules/lib/modules' / KVER / 'modules.dep').write_text('')
        (kdist / 'mirror-buttond').write_bytes(b'new-buttond')
        (kdist / 'kernelrelease').write_text(KVER + '\n')
        (kdist / 'Image').write_bytes(b'kernel')
        (kdist / 'imx8mm-mirror.dtb').write_bytes(b'dtb')
        out = tmp / 'slot'
        digest = hashlib.sha256(ext4.read_bytes()).hexdigest()
        subprocess.run(['python3', str(ROOT / 'image/ab/build-slot.py'), '--rootfs', str(ext4),
                        '--rootfs-sha256', digest, '--kernel-dist', str(kdist), '--tag', 'test',
                        '--out', str(out)], check=True, capture_output=True)
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ['Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img', 'slot.json'])
        slot = json.loads((out / 'slot.json').read_text())
        self.assertEqual(slot['layout'], 'ab-1')
        self.assertEqual(slot['xattrs'], {'usr/local/sbin/helper': {'user.lumenos-test': '01000002'}})
        for name, row in slot['files'].items():
            self.assertEqual(row['sha256'], hashlib.sha256((out / name).read_bytes()).hexdigest())
        listing = subprocess.run(['unsquashfs', '-lln', str(out / 'root.img')], capture_output=True,
                                 text=True, check=True).stdout
        self.assertIn('usr/lib/modules/%s/extra/mirror_reset_now.ko' % KVER, listing)
        self.assertNotIn('6.18.60-old', listing)
        self.assertIn('squashfs-root/lumenos/userdata', listing)
        owner = lambda path: next(l.split()[1] for l in listing.splitlines() if l.endswith('squashfs-root/' + path))
        self.assertEqual(owner('usr/local/sbin/helper'), '%d/%d' % (os.getuid(), os.getgid()), 'owners kept')
        self.assertEqual(owner('usr/lib/modules/%s/extra/mirror_reset_now.ko' % KVER), '0/0')
        self.assertEqual(owner('lumenos/userdata'), '0/0')
        perms = lambda path: next(l.split()[0] for l in listing.splitlines() if l.endswith('squashfs-root/' + path))
        self.assertEqual(perms('usr/bin/sudo'), '-rwsr-xr-x', 'setuid kept')
        self.assertEqual(perms('usr/bin/crontab'), '-rwxr-sr-x', 'setgid kept')
        self.assertEqual(perms('var/tmp'), 'drwxrwxrwt', 'sticky kept')
        cat = lambda p: subprocess.run(['unsquashfs', '-cat', str(out / 'root.img'), p], capture_output=True,
                                       check=True).stdout
        self.assertNotIn(b'MIRRORROOT', cat('etc/fstab'))
        button = cat('usr/local/sbin/mirror-buttond')
        self.assertEqual(button[:6], b'\x7fELF\x02\x01', 'current ARM64 helper is rebuilt, not copied from old kernel dist')
        self.assertIn(b'/run/lumenos-media-local-stop', button)
        button_receipt = json.loads(cat('usr/share/lumenos/button-component.json'))
        self.assertEqual(button_receipt['sha256'], hashlib.sha256(button).hexdigest())
        self.assertEqual(button_receipt['source_sha256'], hashlib.sha256((ROOT / 'tools/mirror-buttond/mirror-buttond.c').read_bytes()).hexdigest())
        self.assertEqual(slot['button_component']['receipt_sha256'], hashlib.sha256(cat('usr/share/lumenos/button-component.json')).hexdigest())
        self.assertEqual(slot['button_component']['binary_sha256'], hashlib.sha256(button).hexdigest())
        self.assertEqual(slot['button_component']['toolchain_lock_sha256'], hashlib.sha256((ROOT / 'build/locks/kernel-sources.json').read_bytes()).hexdigest())
        self.assertEqual(cat('usr/share/lumenos/layout'), b'ab-1\n')
        self.assertEqual(cat('usr/local/sbin/lumenos-os-update'),
                         (ROOT / 'services/lumenos-ab/lumenos-os-update').read_bytes())
        for path in ('etc/systemd/system/multi-user.target.wants/lumenos-boot-ok.service',
                     'etc/systemd/system/timers.target.wants/lumenos-os-update.timer',
                     'etc/systemd/system/sockets.target.wants/lumenos-abctl-status.socket',
                     'etc/systemd/system/lumenos-abctl-status@.service',
                     'etc/systemd/system.conf.d/lumenos-watchdog.conf', 'usr/local/sbin/lumenos-abctl'):
            self.assertIn('squashfs-root/' + path, listing)

    def test_refuses_a_wrong_digest_and_a_non_ab1_kernel(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / 'img').write_bytes(b'x')
        kdist = tmp / 'k'
        kdist.mkdir()
        (kdist / 'kernelrelease').write_text('6.18.60-lumenos-cma256-r2\n')
        r = subprocess.run(['python3', str(ROOT / 'image/ab/build-slot.py'), '--rootfs', str(tmp / 'img'),
                            '--rootfs-sha256', '0' * 64, '--kernel-dist', str(kdist), '--tag', 't',
                            '--out', str(tmp / 'o')], capture_output=True, text=True)
        self.assertIn('not an ab1-profile build', r.stderr)
        (kdist / 'kernelrelease').write_text(KVER + '\n')
        r = subprocess.run(['python3', str(ROOT / 'image/ab/build-slot.py'), '--rootfs', str(tmp / 'img'),
                            '--rootfs-sha256', '0' * 64, '--kernel-dist', str(kdist), '--tag', 't',
                            '--out', str(tmp / 'o2')], capture_output=True, text=True)
        self.assertIn('sha256 mismatch', r.stderr)


if __name__ == '__main__':
    unittest.main()
