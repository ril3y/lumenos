import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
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


class Device(unittest.TestCase):
    def test_cli_on_a_file_backed_device(self):
        dev = Path(tempfile.mkdtemp()) / 'userdata'
        dev.write_bytes(bytes(4096))
        self.assertEqual(A.main(['--device', str(dev), 'init', '--active', 'a']), 0)
        self.assertNotEqual(A.main(['--device', str(dev), 'init', '--active', 'a']), 0, 'never re-initialise')
        self.assertEqual(A.main(['--device', str(dev), 'trial', 'b', '--tries', '2']), 0)
        state = A.choose(dev.read_bytes()[:1024])[1]
        self.assertEqual((state['trial'], state['tries_left']), (b'b', 2))
        self.assertEqual(dev.read_bytes()[1024:], bytes(3072), 'only sectors 0-1 are touched')

    def test_transaction_refuses_a_write_computed_from_stale_data(self):
        dev = Path(tempfile.mkdtemp()) / 'userdata'
        dev.write_bytes(A.pack(b'a', b'\0', 0, 1) + bytes(3584))
        with A.Transaction(str(dev)) as tx:
            data = tx.read()
            index, sector = A.start_trial(data, b'b', 2)
            with open(dev, 'r+b') as other:          # someone else changes the block mid-operation
                other.seek(512); other.write(A.pack(b'b', b'\0', 0, 9))
            with self.assertRaisesRegex(A.ControlError, 'changed during'):
                tx.write(index, sector, data)

    def test_transactions_exclude_each_other(self):
        import fcntl
        dev = Path(tempfile.mkdtemp()) / 'userdata'
        dev.write_bytes(bytes(4096))
        with A.Transaction(str(dev)):
            fd = os.open(dev, os.O_RDONLY)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)


if __name__ == '__main__':
    unittest.main()
