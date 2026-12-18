"""Run the generated A/B boot.scr inside a real U-Boot 2020.04 (sandbox build) and check it
against the Python model in lumenos-abctl.

Skipped unless LUMENOS_UBOOT_SANDBOX points at a sandbox `u-boot` binary built from
v2020.04 with CONFIG_SYS_SDRAM_SIZE >= 1.5 GiB (so the Mirror's real load addresses
are used unchanged). See docs/lumenos-ab-updates.md, "Testing in U-Boot".

Each scenario builds a GPT disk whose partition 9 is an ext4 made by mkfs.ext4 with the
host's default features, holding /slots/{a,b}/{Image,imx8mm-mirror.dtb,initrd}, and
writes the control block into partition 9's sectors 0-1.
"""
import importlib.machinery
import importlib.util
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UBOOT = os.environ.get('LUMENOS_UBOOT_SANDBOX')
_loader = importlib.machinery.SourceFileLoader('abctl', str(ROOT / 'services/lumenos-ab/lumenos-abctl'))
A = importlib.util.module_from_spec(importlib.util.spec_from_loader('abctl', _loader)); _loader.exec_module(A)
_spec = importlib.util.spec_from_file_location('mkboot', ROOT / 'image/ab/make-boot-script.py')
B = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(B)

SECTOR = 512
DATA_LBA = 4096            # partition 9 start
DATA_SECTORS = 32768       # 16 MiB ext4


def gpt_disk(path, part9_image):
    """Primary-GPT-only disk: partitions 1-8 tiny placeholders, 9 = part9_image."""
    total = DATA_LBA + DATA_SECTORS + 64
    entries = bytearray(128 * 128)
    layout = [(40 + 8 * i, 40 + 8 * i + 7) for i in range(8)] + [(DATA_LBA, DATA_LBA + DATA_SECTORS - 1)]
    for i, (first, last) in enumerate(layout):
        name = ('p%d' % (i + 1) if i < 8 else 'userdata').encode('utf-16-le')
        entry = (uuid.UUID('0fc63daf-8483-4772-8e79-3d69d8477de4').bytes_le + uuid.uuid4().bytes_le
                 + struct.pack('<QQQ', first, last, 0) + name)
        entries[i * 128:i * 128 + len(entry)] = entry
    header = bytearray(struct.pack('<8sIIIIQQQQ16sQIII', b'EFI PART', 0x10000, 92, 0, 0, 1, total - 1,
                                   34, total - 34, uuid.uuid4().bytes_le, 2, 128, 128, zlib.crc32(entries)))
    struct.pack_into('<I', header, 16, zlib.crc32(header))
    mbr = bytearray(512)
    mbr[446:462] = bytes([0, 0, 2, 0, 0xee, 0xff, 0xff, 0xff]) + struct.pack('<II', 1, min(total - 1, 0xffffffff))
    mbr[510:512] = b'\x55\xaa'
    with open(path, 'wb') as f:
        f.truncate(total * SECTOR)
        f.write(mbr); f.write(header.ljust(SECTOR, b'\0')); f.write(entries)
        f.seek(DATA_LBA * SECTOR); f.write(Path(part9_image).read_bytes())


@unittest.skipUnless(UBOOT and Path(UBOOT).is_file(), 'set LUMENOS_UBOOT_SANDBOX to a U-Boot 2020.04 sandbox binary')
class SandboxBootScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        tree = cls.tmp / 'tree'
        for slot in 'ab':
            d = tree / 'slots' / slot
            d.mkdir(parents=True)
            for name in ('Image', 'imx8mm-mirror.dtb', 'initrd'):
                (d / name).write_bytes(('%s-%s\n' % (slot, name)).encode() * 64)
        cls.ext4 = cls.tmp / 'userdata.ext4'
        with open(cls.ext4, 'wb') as f:
            f.truncate(DATA_SECTORS * SECTOR)
        subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-L', 'LUMENOS', '-d', str(tree), str(cls.ext4)], check=True)
        cls.features = subprocess.run(['/usr/sbin/dumpe2fs', '-h', str(cls.ext4)], capture_output=True, text=True).stdout

    def run_uboot(self, sectors, drop=()):
        work = Path(tempfile.mkdtemp(dir=self.tmp))
        part = work / 'p9'
        shutil.copy(self.ext4, part)
        if drop:   # remove a slot's kernel so ext4load fails for it
            subprocess.run(['/usr/sbin/debugfs', '-w', '-R', 'rm /slots/%s/Image' % drop, str(part)],
                           check=True, capture_output=True)
        with open(part, 'r+b') as f:
            f.write(sectors)
        disk = work / 'disk.img'
        gpt_disk(disk, part)
        scr = work / 'boot.scr'
        scr.write_bytes(B.legacy_image(B.script(DATA_LBA, iface='host', dev='0', part='9'), epoch=0))
        out = subprocess.run([UBOOT, '-c', 'host bind 0 %s; load hostfs - 0x40800000 %s; source 0x40800000' % (disk, scr)],
                             capture_output=True, text=True, timeout=60).stdout
        after = disk.read_bytes()[DATA_LBA * SECTOR:DATA_LBA * SECTOR + 2 * SECTOR]
        return out, after

    def check(self, sectors, drop=()):
        out, after = self.run_uboot(bytes(sectors), drop)
        booted = re.findall(r'A/B: booting slot ([ab])', out)
        self.assertTrue(booted, out[-2000:])
        slot, writes, fallback = A.plan_boot(bytes(sectors))
        expect = bytearray(sectors)
        for i, s in writes:
            expect[i * SECTOR:(i + 1) * SECTOR] = s
        self.assertEqual(after, bytes(expect), 'U-Boot wrote exactly what the model writes')
        expected_order = [slot.decode()] if not drop or drop != slot.decode() else []
        expected_order += [fallback.decode()]
        self.assertEqual(booted[0], expected_order[0], out[-2000:])
        return booted, out

    def test_ext4_features_are_readable(self):
        out, _ = self.run_uboot(bytes(1024))
        self.assertIn('booting slot a', out, 'U-Boot 2020.04 read our mkfs.ext4 (%s)'
                      % re.search(r'Filesystem features:(.*)', self.features).group(1).strip())

    def test_no_control_block_boots_a(self):
        self.check(bytearray(1024))

    def test_active_without_trial(self):
        for active in (b'a', b'b'):
            self.check(bytearray(A.pack(active, b'\0', 0, 5) + bytes(512)))

    def test_trial_decrements_into_the_other_copy_and_boots_the_trial(self):
        for first, second in ((A.pack(b'a', b'b', 3, 9), A.pack(b'a', b'\0', 0, 8)),
                              (A.pack(b'a', b'\0', 0, 8), A.pack(b'a', b'b', 1, 9)),
                              (A.pack(b'b', b'a', 255, 0xffffffff), bytes(512))):
            booted, _ = self.check(bytearray(first + second))

    def test_exhausted_trial_boots_active(self):
        self.check(bytearray(A.pack(b'a', b'b', 0, 4) + A.pack(b'a', b'b', 1, 3)))

    def test_invalid_copies_are_ignored_exactly_like_the_model(self):
        good = A.pack(b'b', b'\0', 0, 3)
        for at in (0, 4, 5, 6, 7, 9, 497, 509):
            bad = bytearray(A.pack(b'a', b'b', 2, 4)); bad[at] ^= 0x20
            with self.subTest(at=at):
                self.check(bytearray(bytes(bad) + good))
        semantic = bytearray(A.pack(b'a', b'b', 2, 4))
        semantic[6:7] = b'a'                                   # trial == active, fix the check
        semantic[496:508] = bytes(b ^ 0xff for b in semantic[:12])
        self.check(bytearray(bytes(semantic) + good))

    def test_missing_slot_files_fall_back_to_the_other_slot(self):
        booted, out = self.check(bytearray(A.pack(b'a', b'b', 2, 1) + bytes(512)), drop='b')
        self.assertEqual(booted[0], 'a', out[-1500:])


if __name__ == '__main__':
    unittest.main()
