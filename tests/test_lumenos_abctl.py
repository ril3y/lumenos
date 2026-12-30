import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock
import shutil
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('abctl', str(ROOT / 'services/lumenos-ab/lumenos-abctl'))
spec = importlib.util.spec_from_loader('abctl', loader)
A = importlib.util.module_from_spec(spec); loader.exec_module(A)
EMPTY = bytes(A.SECTOR)


def disk(c0=EMPTY, c1=EMPTY):
    return bytearray(c0 + c1)


def apply(d, writes):
    for i, s in writes:
        d[i * A.SECTOR:(i + 1) * A.SECTOR] = s
    return d


class Format(unittest.TestCase):
    def test_round_trip_and_known_bytes(self):
        s = A.pack(b'a', b'b', 3, 7)
        self.assertEqual(len(s), 512)
        self.assertEqual(s[:12], b'LMAB\x01ab\x03\x07\x00\x00\x00')
        self.assertEqual(A.unpack(s), {'active': b'a', 'trial': b'b', 'tries_left': 3, 'seq': 7})

    def test_rejects_corruption_and_bad_states(self):
        s = bytearray(A.pack(b'a', b'\0', 0, 1))
        for at in (0, 4, 5, 9, 497, 509):
            bad = bytearray(s); bad[at] ^= 0x40
            self.assertIsNone(A.unpack(bytes(bad)), at)
        self.assertIsNone(A.unpack(EMPTY))
        for args in ((b'a', b'a', 1, 1), (b'c', b'\0', 0, 1), (b'a', b'\0', 2, 1)):
            with self.assertRaises(A.ControlError):
                A.pack(*args)


class Choice(unittest.TestCase):
    def test_higher_valid_seq_wins_and_corrupt_copy_is_ignored(self):
        old, new = A.pack(b'a', b'\0', 0, 4), A.pack(b'b', b'\0', 0, 5)
        self.assertEqual(A.choose(bytes(disk(old, new)))[1]['active'], b'b')
        self.assertEqual(A.choose(bytes(disk(new, old)))[1]['active'], b'b')
        torn = bytearray(new); torn[500] ^= 1
        self.assertEqual(A.choose(bytes(disk(old, bytes(torn))))[1]['active'], b'a')
        self.assertEqual(A.choose(bytes(disk())), (None, None))

    def test_no_block_boots_a_without_writing(self):
        self.assertEqual(A.plan_boot(bytes(disk())), (b'a', [], None))


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.d = disk(A.pack(b'a', b'\0', 0, 1))

    def boot(self):
        slot, writes, fallback = A.plan_boot(bytes(self.d))
        apply(self.d, writes)
        return slot

    def test_successful_update(self):
        apply(self.d, [A.start_trial(bytes(self.d), b'b', 3)])
        self.assertEqual(self.boot(), b'b')
        write, outcome = A.boot_ok(bytes(self.d), b'b')
        self.assertEqual(outcome, 'committed'); apply(self.d, [write])
        state = A.choose(bytes(self.d))[1]
        self.assertEqual((state['active'], state['trial']), (b'b', b'\0'))
        self.assertEqual(self.boot(), b'b')

    def test_failed_update_falls_back_after_tries_and_is_cleared(self):
        apply(self.d, [A.start_trial(bytes(self.d), b'b', 3)])
        self.assertEqual([self.boot() for _ in range(4)], [b'b', b'b', b'b', b'a'])
        write, outcome = A.boot_ok(bytes(self.d), b'a')
        self.assertEqual(outcome, 'trial-failed'); apply(self.d, [write])
        state = A.choose(bytes(self.d))[1]
        self.assertEqual((state['active'], state['trial'], state['tries_left']), (b'a', b'\0', 0))
        self.assertEqual(self.boot(), b'a')

    def test_power_cut_during_any_boot_write_never_loses_the_good_copy(self):
        apply(self.d, [A.start_trial(bytes(self.d), b'b', 2)])
        slot, writes, _ = A.plan_boot(bytes(self.d))
        (index, sector), = writes
        chosen_index, before = A.choose(bytes(self.d))
        self.assertNotEqual(index, chosen_index, 'boot writes go to the other copy')
        for cut in (0, 1, 256, 511):
            torn = bytearray(self.d)
            torn[index * 512:index * 512 + cut] = sector[:cut]
            torn[index * 512 + cut:(index + 1) * 512] = b'\xff' * (512 - cut)
            state = A.choose(bytes(torn))[1]
            self.assertIn(state, (before, A.unpack(sector)))

    def test_trial_refuses_active_slot_and_missing_block(self):
        with self.assertRaises(A.ControlError):
            A.start_trial(bytes(self.d), b'a')
        with self.assertRaises(A.ControlError):
            A.start_trial(bytes(disk()), b'b')


class Rules(unittest.TestCase):
    def test_only_a_counted_trial_has_a_fallback(self):
        self.assertEqual(A.plan_boot(bytes(disk(A.pack(b'a', b'b', 2, 5))))[2], b'a')
        for block in (A.pack(b'a', b'\0', 0, 5), A.pack(b'a', b'b', 0, 5)):
            self.assertIsNone(A.plan_boot(bytes(disk(block)))[2])
        slot, writes, fallback = A.plan_boot(bytes(disk(A.pack(b'a', b'b', 2, 5))), write_ok=False)
        self.assertEqual((slot, fallback), (b'a', None), 'uncounted trial is never booted')

    def test_seq_never_wraps(self):
        top = bytes(disk(A.pack(b'a', b'b', 3, 0xffffffff)))
        self.assertEqual(A.plan_boot(top), (b'a', [], None))
        self.assertEqual(A.boot_ok(top, b'a'), (None, 'unchanged'), 'no write is needed, none made')
        with self.assertRaisesRegex(A.ControlError, 'exhausted'):
            A.boot_ok(bytes(disk(A.pack(b'a', b'b', 0, 0xffffffff))), b'a')   # clearing needs a write
        with self.assertRaisesRegex(A.ControlError, 'too close'):
            A.start_trial(bytes(disk(A.pack(b'a', b'\0', 0, A.SEQ_TRIAL_LIMIT))), b'b')

    def test_boot_ok_refuses_a_slot_boot_scr_would_never_boot(self):
        with self.assertRaisesRegex(A.ControlError, 'neither active nor on trial'):
            A.boot_ok(bytes(disk(A.pack(b'a', b'\0', 0, 5))), b'b')


SIZE = 8 << 20                       # an 8 MiB userdata stand-in
COPY0, COPY1 = SIZE - (1 << 20), SIZE - (1 << 19)


def device(copy0=bytes(512), copy1=bytes(512)):
    dev = Path(tempfile.mkdtemp()) / 'userdata'
    data = bytearray(SIZE)
    data[COPY0:COPY0 + 512], data[COPY1:COPY1 + 512] = copy0, copy1
    dev.write_bytes(bytes(data))
    return dev


class Device(unittest.TestCase):
    def test_copies_sit_outside_the_filesystem_at_the_partition_end(self):
        self.assertEqual(A.copy_offsets(SIZE), (COPY0, COPY1))
        self.assertGreaterEqual(COPY1 - COPY0, 512 * 1024, 'one device write cannot tear both')
        self.assertLessEqual(SIZE - A.CONTROL_RESERVE, COPY0, 'both copies are in the reserved tail')
        for bad in (SIZE + 1, 1 << 20):
            with self.assertRaises(A.ControlError):
                A.copy_offsets(bad)

    def test_cli_on_a_file_backed_device(self):
        dev = device()
        self.assertEqual(A.main(['--device', str(dev), 'init', '--active', 'a']), 0)
        self.assertNotEqual(A.main(['--device', str(dev), 'init', '--active', 'a']), 0, 'never re-initialise')
        self.assertEqual(A.main(['--device', str(dev), 'trial', 'b', '--tries', '2']), 0)
        data = dev.read_bytes()
        state = A.choose(data[COPY0:COPY0 + 512] + data[COPY1:COPY1 + 512])[1]
        self.assertEqual((state['trial'], state['tries_left']), (b'b', 2))
        rest = bytearray(data)
        rest[COPY0:COPY0 + 512] = rest[COPY1:COPY1 + 512] = bytes(512)
        self.assertEqual(bytes(rest), bytes(SIZE), 'only the two copies are touched; sectors 0-1 stay zero')

    def test_live_status_reads_the_mounted_block_with_this_boots_id_and_never_a_named_device(self):
        import contextlib, io, json, tempfile
        dev = device()
        self.assertEqual(A.main(['--device', str(dev), 'init', '--active', 'a']), 0)
        self.assertNotEqual(A.main(['--device', str(dev), 'live-status']), 0, 'no selectable device')
        boot = Path(tempfile.mkdtemp()) / 'boot_id'
        boot.write_text('11111111-2222-3333-4444-555555555555\n')
        out = io.StringIO()
        with mock.patch.object(A, 'BOOT_ID_FILE', str(boot)), \
             mock.patch.object(A, 'booted', lambda writable=False: A.Transaction(str(dev), writable)), \
             contextlib.redirect_stdout(out):
            self.assertEqual(A.main(['live-status']), 0)
        self.assertEqual(json.loads(out.getvalue()),
                         {'boot_id': '11111111-2222-3333-4444-555555555555', 'copy': 0,
                          'state': {'active': 'a', 'seq': 1, 'tries_left': 0, 'trial': None}})

    def test_transaction_refuses_a_write_computed_from_stale_data(self):
        dev = device(A.pack(b'a', b'\0', 0, 1))
        with A.Transaction(str(dev)) as tx:
            data = tx.read()
            index, sector = A.start_trial(data, b'b', 2)
            with open(dev, 'r+b') as other:          # someone else changes the block mid-operation
                other.seek(COPY1); other.write(A.pack(b'b', b'\0', 0, 9))
            with self.assertRaisesRegex(A.ControlError, 'changed during'):
                tx.write(index, sector, data)

    def test_transactions_exclude_each_other(self):
        import fcntl
        dev = device()
        with A.Transaction(str(dev)):
            fd = os.open(dev, os.O_RDONLY)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)


class Binding(unittest.TestCase):
    """The running system's control block is the mounted userdata's own partition, never a name."""
    UUID = uuid.UUID('2f1c0d4e-8a3b-4c5d-9e6f-0123456789ab')
    SIZE = 64 << 20

    def superblock(self, uuid_=None, fs_bytes=None):
        sb = bytearray(1024)
        sb[0x38:0x3a] = b'\x53\xef'
        sb[0x68:0x78] = (uuid_ or self.UUID).bytes
        sb[0x18:0x1c] = (2).to_bytes(4, 'little')                     # 4 KiB blocks
        sb[0x04:0x08] = ((fs_bytes or self.SIZE - (1 << 20)) // 4096).to_bytes(4, 'little')
        return bytes(sb)

    def st(self, rdev=0x10309, mode=0o60600):
        return type('S', (), {'st_mode': mode, 'st_rdev': rdev})()

    def test_the_mounted_partition_with_the_right_uuid_and_reserve_is_accepted(self):
        A.check_binding(self.st(), self.superblock(), self.SIZE, 0x10309, self.UUID)

    def test_another_disk_is_refused(self):
        with self.assertRaisesRegex(A.ControlError, 'not the one backing'):
            A.check_binding(self.st(rdev=0x10319), self.superblock(), self.SIZE, 0x10309, self.UUID)

    def test_a_regular_file_is_refused(self):
        with self.assertRaisesRegex(A.ControlError, 'not the one backing'):
            A.check_binding(self.st(mode=0o100600), self.superblock(), self.SIZE, 0x10309, self.UUID)

    def test_a_different_filesystem_is_refused(self):
        other = uuid.UUID('9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d')
        with self.assertRaisesRegex(A.ControlError, 'UUID does not match'):
            A.check_binding(self.st(), self.superblock(other), self.SIZE, 0x10309, self.UUID)

    def test_a_filesystem_over_the_control_area_is_refused(self):
        with self.assertRaisesRegex(A.ControlError, 'reaches into'):
            A.check_binding(self.st(), self.superblock(fs_bytes=self.SIZE), self.SIZE, 0x10309, self.UUID)

    def test_the_device_is_named_from_the_mount_not_a_partition_label(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        node = tmp / 'sys/dev/block/259:9'
        node.mkdir(parents=True)
        (node / 'partition').write_text('9\n')
        (node / 'uevent').write_text('MAJOR=259\nMINOR=9\nDEVNAME=mmcblk2p9\nPARTNAME=userdata\n')
        mount, parent = os.makedev(259, 9), os.makedev(0, 33)
        real = A.os.stat
        def fake(path, *args, **kw):
            path = str(path)
            if path in ('/lumenos/userdata', '/lumenos'):
                return type('S', (), {'st_dev': mount if path.endswith('userdata') else parent})()
            return real(path, *args, **kw)
        A.os.stat = fake
        self.addCleanup(setattr, A.os, 'stat', real)
        self.assertEqual(A.mounted_device(sysfs=str(tmp / 'sys')), ('/dev/mmcblk2p9', mount))
        parent = mount                                    # userdata not mounted: same device as its parent
        with self.assertRaisesRegex(A.ControlError, 'not a mount point'):
            A.mounted_device(sysfs=str(tmp / 'sys'))

    def test_the_cli_init_needs_an_explicit_device(self):
        self.assertEqual(A.main(['init', '--active', 'a']), 1)


if __name__ == '__main__':
    unittest.main()
