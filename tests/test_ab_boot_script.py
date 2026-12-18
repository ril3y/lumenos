import importlib.util
import re
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('mkboot', ROOT / 'image/ab/make-boot-script.py')
B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)


class BootScript(unittest.TestCase):
    def setUp(self):
        self.text = B.script(14991360)

    def test_never_writes_the_environment_and_writes_only_one_userdata_sector(self):
        self.assertNotRegex(self.text, r'\b(saveenv|env save|env default|ext4write|fatwrite|mmc erase)\b')
        writes = re.findall(r'mmc write (0x[0-9a-f]+) (0x[0-9a-f]+) (\d+)', self.text)
        self.assertEqual(sorted(writes), [('0x4fe00000', hex(14991360), '1'), ('0x4fe00200', hex(14991361), '1')])
        self.assertIn('mmc read 0x4fe00000 %s 2' % hex(14991360), self.text)

    def test_trial_is_booted_only_after_the_counter_write_succeeds(self):
        for sel in (0, 1):
            body = self.text.split('if itest ${ab_sel} == %d; then' % (sel + 1))[1].split('\nfi\n')[0]
            write = body.index('write ')
            self.assertLess(write, body.index('setenv ab_boot_hex ${ab_t}'))
            self.assertIn('else\n      echo "A/B: control block write failed', body)

    def test_both_slots_are_tried_and_the_slot_is_passed_to_linux(self):
        self.assertEqual(self.text.count('booti 0x40480000 0x48000000:${filesize} 0x44480000'), 2)
        self.assertIn('lumenos.slot=${ab_boot}', self.text)
        self.assertIn('lumenos.slot=${ab_fall}', self.text)
        self.assertIn('ext4load mmc 2:9 0x48000000 /slots/${ab_boot}/initrd', self.text)

    def test_legacy_image_header_is_valid(self):
        img = B.legacy_image(self.text, epoch=0)
        magic, hcrc, _t, size, _l, _e, dcrc = struct.unpack_from('>IIIIIII', img)
        header = bytearray(img[:64]); header[4:8] = bytes(4)
        self.assertEqual((magic, hcrc), (0x27051956, zlib.crc32(bytes(header))))
        self.assertEqual((size, dcrc), (len(img) - 64, zlib.crc32(img[64:])))
        self.assertEqual(img[28:32], bytes([5, 22, 6, 0]))
        self.assertEqual(B.legacy_image(self.text, 0), img, 'reproducible')

    def test_cli_refuses_to_overwrite_and_rejects_bad_lba(self):
        d = Path(tempfile.mkdtemp())
        B.main(['--userdata-lba', '100', '--out', str(d / 's')])
        with self.assertRaises(FileExistsError):
            B.main(['--userdata-lba', '100', '--out', str(d / 's')])
        with self.assertRaises(ValueError):
            B.script(0)


if __name__ == '__main__':
    unittest.main()
