"""The generic boot image reserves an 8 KiB boot.scr: room for the A/B boot script."""
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load('boot_slot_profile', 'image/check-image-profile.py')
F = load('boot_slot_flash', 'image/flash-mirror.py')
MKFS = next((p for p in ('/usr/sbin/mkfs.vfat', '/sbin/mkfs.vfat') if Path(p).exists()), None)


def ab_script(directory):
    out = Path(directory) / 'ab-boot.scr'
    subprocess.run(['python3', '-I', str(ROOT / 'image/ab/make-boot-script.py'), '--userdata-lba', '14991360',
                    '--userdata-sectors', '15269888', '--data-uuid', '0f0e0d0c-0b0a-4908-8706-050403020100',
                    '--out', str(out)], check=True, capture_output=True)
    return out.read_bytes()


class BootSlotContract(unittest.TestCase):
    def test_one_size_everywhere(self):
        text = (ROOT / 'image/build-image.sh').read_text()
        slots = dict(re.findall(r"b'@@(MIRROR_\w+_SLOT)@@'\.ljust\((\d+),", text))
        self.assertEqual(slots, {'MIRROR_BOOTSCR_SLOT': str(P.BOOT_SCRIPT_SLOT_BYTES),
                                 'MIRROR_CONFIG_SLOT': str(P.CONFIG_SLOT_BYTES)})
        self.assertEqual(P.BOOT_SCRIPT_SLOT_BYTES, 8192)
        self.assertEqual((F.BOOT_SLOT_SIZE, F.CONFIG_SLOT_SIZE), (P.BOOT_SCRIPT_SLOT_BYTES, P.CONFIG_SLOT_BYTES))
        self.assertIn('check-image-profile.py" boot --image "$OUT/mirror-boot.img"', text)

    def test_ab_script_needs_more_than_the_old_reservation_and_fits_the_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            size = len(ab_script(tmp))
        self.assertGreater(size, 2048)
        self.assertLessEqual(size, P.BOOT_SCRIPT_SLOT_BYTES)


@unittest.skipUnless(MKFS and shutil.which('mcopy'), 'needs dosfstools and mtools')
class BootImage(unittest.TestCase):
    def make(self, directory, boot_bytes=8192):
        """The FAT image exactly as build-image.sh makes it (step 7/7)."""
        directory = Path(directory)
        image, files = directory / 'mirror-boot.img', directory / 'bootmnt'
        files.mkdir()
        with open(image, 'wb') as f:
            f.truncate(64 << 20)
        subprocess.run([MKFS, '--invariant', '-F', '16', '-n', 'MIRRORBOOT', str(image)], check=True, capture_output=True)
        (files / 'boot.scr').write_bytes(b'@@MIRROR_BOOTSCR_SLOT@@'.ljust(boot_bytes, b'\n'))
        (files / 'mirror-config.txt').write_bytes(b'@@MIRROR_CONFIG_SLOT@@'.ljust(4096, b'\n'))
        (files / 'imx8mm-mirror.dtb').write_bytes(b'\xd0\x0d\xfe\xed' + bytes(4000))
        (files / 'Image').write_bytes(b'kernel' * 5000)
        subprocess.run(['mcopy', '-m', '-i', str(image), *(str(files / n) for n in
                        ('boot.scr', 'mirror-config.txt', 'imx8mm-mirror.dtb', 'Image')), '::/'], check=True)
        return image

    def test_generated_image_passes_and_an_old_2k_reservation_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(P.check_boot_image(self.make(tmp))['boot_script_slot_bytes'], 8192)
            self.assertEqual(P.main(['boot', '--image', str(Path(tmp) / 'mirror-boot.img')]), 0)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, '8192'):
                P.check_boot_image(self.make(tmp, boot_bytes=2048))

    def test_ab_script_patched_in_place_stays_inside_boot_scr(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make(tmp)
            boot = bytearray(path.read_bytes())
            script = ab_script(tmp)
            offset, length = P.reserved_boot_files(bytes(boot))['BOOT.SCR']
            before = bytes(boot)
            F.patch_slot(boot, F.BOOT_SLOT, F.BOOT_SLOT_SIZES, script)
            self.assertEqual(bytes(boot[offset:offset + len(script)]), script)
            self.assertEqual(boot[:offset], before[:offset])
            self.assertEqual(boot[offset + length:], before[offset + length:])

    def test_legacy_2k_image_takes_a_legacy_script_but_never_an_overflowing_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            boot = bytearray(self.make(tmp, boot_bytes=2048).read_bytes())
            F.patch_slot(bytearray(boot), F.BOOT_SLOT, F.BOOT_SLOT_SIZES, F.make_boot_scr('0' * 8 + '-01', stamp=0))
            with self.assertRaises(SystemExit):
                F.patch_slot(boot, F.BOOT_SLOT, F.BOOT_SLOT_SIZES, ab_script(tmp))


if __name__ == '__main__':
    unittest.main()
