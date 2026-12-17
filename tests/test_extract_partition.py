import importlib.util
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('extract_partition', ROOT / 'scripts/extract-partition.py')
X = importlib.util.module_from_spec(spec); spec.loader.exec_module(X)


def make_image(path, parts, sectors=256):
    entries = bytearray(128 * 128)
    for i, (name, first, last, fill) in enumerate(parts):
        e = struct.pack('<16s16sQQQ', b'\x01' * 16, bytes([i + 1]) * 16, first, last, 0) + name.encode('utf-16-le')
        entries[i * 128:i * 128 + len(e)] = e
    ecrc = zlib.crc32(entries)
    head = bytearray(X.HEADER.pack(b'EFI PART', 0x10000, 92, 0, 0, 1, sectors - 1, 34, sectors - 34,
                                   b'\x02' * 16, 2, 128, 128, ecrc))
    struct.pack_into('<I', head, 16, zlib.crc32(head))
    img = bytearray(sectors * 512)
    img[512:512 + 92] = head
    img[1024:1024 + len(entries)] = entries
    for _name, first, last, fill in parts:
        img[first * 512:(last + 1) * 512] = bytes([fill]) * ((last - first + 1) * 512)
    path.write_bytes(bytes(img))


class ExtractPartition(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.img = self.d / 'emmc.img'
        make_image(self.img, [('boot_a', 40, 49, 0xaa), ('boot_b', 50, 59, 0xbb)])

    def test_extracts_named_partition_from_its_own_gpt(self):
        X.main([str(self.img), 'boot_b', str(self.d / 'out')])
        self.assertEqual((self.d / 'out').read_bytes(), b'\xbb' * 5120)

    def test_refuses_existing_output_missing_name_and_bad_crc(self):
        (self.d / 'out').write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            X.main([str(self.img), 'boot_a', str(self.d / 'out')])
        self.assertEqual((self.d / 'out').read_bytes(), b'keep')
        with self.assertRaisesRegex(SystemExit, 'found 0 times'):
            X.main([str(self.img), 'nope', str(self.d / 'x')])
        raw = bytearray(self.img.read_bytes()); raw[1024 + 60] ^= 1; self.img.write_bytes(bytes(raw))
        with self.assertRaisesRegex(SystemExit, 'entry array CRC'):
            X.main([str(self.img), 'boot_a', str(self.d / 'y')])

    def test_refuses_truncated_capture(self):
        raw = self.img.read_bytes(); self.img.write_bytes(raw[:55 * 512])
        with self.assertRaisesRegex(SystemExit, 'past the end'):
            X.main([str(self.img), 'boot_b', str(self.d / 'z')])
        self.assertFalse((self.d / 'z').exists())


if __name__ == '__main__':
    unittest.main()
