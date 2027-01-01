#!/usr/bin/env python3
"""Applied backlight evidence: the root dimmer reads the panel's own files back after every
attempt and publishes what they say; control believes only a fresh root-owned record of them.
The policy's intent (display_state, the UI-state record) is not evidence of light."""
import errno
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


D = load('backlight_state_dim', 'services/lumenos-dim/lumenos-dim.py')
I = load('backlight_state_indicator', 'services/lumenos-control/server/indicator.py')
BOOT = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
LEVELS = {'full': 100, 'predim': 40, 'quiet': 5}


class Panel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bl = Path(self.tmp.name) / 'bl'
        self.bl.mkdir()
        self.put(bl_power='4', brightness='0', max_brightness='100')
        self.fail, self.tried = set(), []
        self.panel = D.Backlight(str(self.bl), LEVELS, ramp_ms=0, sleep=lambda seconds: None, log=lambda text: None)
        real = self.panel.write

        def write(path, value):
            name = Path(path).name
            self.tried.append((name, str(value)))
            return False if name in self.fail else real(path, value)
        self.panel.write = write

    def put(self, **files):
        for name, value in files.items():
            (self.bl / name).write_text(value)

    def files(self):
        return (self.bl / 'bl_power').read_text(), (self.bl / 'brightness').read_text()

    def step(self, mode):
        return self.panel.evidence(mode, self.panel.apply(mode))


class Applying(Panel):
    def test_a_wake_is_applied_and_read_back(self):
        self.assertEqual(self.step('full'), {'mode': 'full', 'power': 'on', 'brightness': 100, 'level': 100, 'lit': True})
        self.assertEqual(self.files(), ('0', '100'))
        self.assertEqual(self.step('off'), {'mode': 'off', 'power': 'off', 'brightness': 0, 'level': 0, 'lit': False})
        self.assertEqual(self.files(), ('4', '0'))

    def test_a_failed_power_write_is_not_success_and_is_retried(self):
        self.fail = {'bl_power'}
        for attempt in range(3):
            got = self.step('full')
            self.assertEqual((got['power'], got['lit'], self.files()[0]), ('off', False, '4'), attempt)
        self.assertEqual([name for name, value in self.tried].count('bl_power'), 3, 'one try per poll, every poll')
        self.assertEqual(self.files()[1], '0', 'no brightness behind a panel that is not powered')
        self.fail = set()
        self.assertEqual(self.step('full'), {'mode': 'full', 'power': 'on', 'brightness': 100, 'level': 100, 'lit': True})

    def test_a_failed_brightness_write_is_not_success_and_is_retried(self):
        self.fail = {'brightness'}
        for attempt in range(2):
            got = self.step('full')
            self.assertEqual((got['power'], got['brightness'], got['lit']), ('on', 0, False), attempt)
        self.fail = set()
        self.assertIs(self.step('full')['lit'], True)

    def test_a_panel_darkened_by_something_else_is_seen_and_relit(self):
        self.assertIs(self.step('full')['lit'], True)
        for change in ({'bl_power': '4'}, {'brightness': '0'}, {'brightness': '37'}):
            self.put(**change)
            self.assertIs(self.panel.evidence('full')['lit'], False, change)   # what the files say, not what was done before
            self.assertIs(self.step('full')['lit'], True, change)
            self.assertEqual(self.files(), ('0', '100'))

    def test_a_failed_power_down_is_retried_too(self):
        self.step('full')
        self.fail = {'bl_power'}
        self.assertEqual(self.step('off')['power'], 'on')
        self.fail = set()
        self.assertEqual((self.step('off')['power'], self.files()), ('off', ('4', '0')))

    def test_lit_means_exactly_this_modes_level(self):
        self.step('full')
        self.assertIs(self.panel.evidence('predim')['lit'], False)             # files still say 100, predim means 40
        self.assertEqual(self.step('predim'), {'mode': 'predim', 'power': 'on', 'brightness': 40, 'level': 40, 'lit': True})
        self.assertIs(self.panel.evidence('off')['lit'], False)
        self.put(bl_power='1')
        self.assertEqual(self.panel.evidence('predim')['power'], 'off', 'anything but 0 is not on')
        self.put(bl_power='x')
        self.assertEqual((self.panel.evidence('predim')['power'], self.panel.evidence('predim')['lit']), ('unknown', False))

    def test_a_power_file_that_cannot_be_examined_is_unknown_not_absent(self):
        """Only ENOENT means there is no power file. EIO, EACCES and the like say nothing about it."""
        self.put(bl_power='4', brightness='100')
        real = os.lstat
        for code, want in ((errno.EIO, 'unknown'), (errno.EACCES, 'unknown'), (errno.ELOOP, 'unknown'), (errno.ENOENT, 'absent')):
            def lstat(path, *args, **kwargs):
                if str(path) == str(self.bl / 'bl_power'):
                    raise OSError(code, os.strerror(code))
                return real(path, *args, **kwargs)
            with patch.object(os, 'lstat', lstat):
                got = self.panel.evidence('full')
            self.assertEqual((got['power'], got['brightness'], got['lit']), (want, 100, False), errno.errorcode[code])
        self.put(bl_power='0')
        self.assertIs(self.panel.evidence('full')['lit'], True)

    def test_a_backlight_without_a_power_file_is_judged_by_brightness(self):
        (self.bl / 'bl_power').unlink()
        """Brightness-only dimming still works, but nothing attests power: never lit for the camera."""
        self.assertEqual(self.step('full'), {'mode': 'full', 'power': 'absent', 'brightness': 100, 'level': 100, 'lit': False})
        self.assertFalse((self.bl / 'bl_power').exists())
        self.assertEqual(self.step('off'), {'mode': 'off', 'power': 'absent', 'brightness': 0, 'level': 0, 'lit': False})


class Record(Panel):
    """Publisher and control's reader on the same file, under a trust root this user stands in for root in."""
    def setUp(self):
        super().setUp()
        self.root = Path(self.tmp.name) / 'root'
        (self.root / 'run/lumenos').mkdir(parents=True)
        for folder in (self.root, self.root / 'run', self.root / 'run/lumenos'):
            os.chmod(folder, 0o755)
        self.path = self.root / 'run/lumenos/backlight.json'
        self.now = 1000.0
        self.publisher = D.BacklightStatePublisher(str(self.path), 100, log=lambda text: None)
        self.reader = self.reading()

    def reading(self, owners=None):
        return I.PanelState(self.path, owners={os.getuid()} if owners is None else owners, trust_root=self.root, clock=lambda: self.now, boot_id=None)

    def publish(self, mode='full', at=None):
        return self.publisher.publish(self.step(mode), self.now if at is None else at)

    def lit(self, reader=None):
        reader = reader or self.reader
        reader.cached_at = float('-inf')
        return reader()

    def test_the_record_is_the_read_back_and_control_believes_it(self):
        self.assertFalse(self.lit(), 'no record: not lit')
        got = self.publish()
        self.assertEqual(json.loads(self.path.read_bytes()), got)
        self.assertEqual(set(got), D.BACKLIGHT_STATE_FIELDS)
        self.assertEqual(got, {'schema': 1, 'boot_id': BOOT, 'generation': self.publisher.generation, 'seq': 1, 'mono_ms': 1000000, 'valid_for_ms': 3000,
                               'mode': 'full', 'power': 'on', 'brightness': 100, 'level': 100, 'max_brightness': 100, 'lit': True})
        status = self.path.lstat()
        self.assertEqual((stat.S_IMODE(status.st_mode), status.st_nlink, sorted(p.name for p in self.path.parent.iterdir())), (0o644, 1, ['backlight.json']))
        self.assertTrue(self.lit())
        self.assertEqual(self.publish()['seq'], 2)
        self.assertFalse(self.publish('off')['lit'])
        self.assertFalse(self.lit())

    def test_both_sides_name_the_same_record(self):
        self.assertEqual(D.BACKLIGHT_STATE_FIELDS, I.BACKLIGHT_STATE_FIELDS)
        self.assertEqual((D.DEFAULTS['BACKLIGHT_STATE_FILE'], D.BACKLIGHT_STATE_MAX_AGE_MS), (str(I.BACKLIGHT_STATE), I.BACKLIGHT_STATE_MAX_AGE_MS))
        self.assertEqual(I.PanelState().owners, frozenset({0}), 'production: root only, never the UI user or control itself')
        conf = (ROOT / 'rootfs/overlay/etc/tmpfiles.d/lumenos-sensors.conf').read_text()
        self.assertIn('d /run/lumenos 0755 root root -', conf.splitlines())

    def test_a_failed_wake_publishes_not_lit(self):
        self.fail = {'bl_power'}
        got = self.publish()
        self.assertEqual((got['mode'], got['power'], got['lit']), ('full', 'off', False))
        self.assertFalse(self.lit())
        self.fail = set()
        self.publish()
        self.assertTrue(self.lit())

    def test_stale_future_and_other_boot_records_are_not_evidence(self):
        self.publish()
        for age, want in ((0, True), (3.0, True), (3.001, False), (60, False), (-0.001, False)):
            stamp = self.now
            self.now = stamp + age
            self.assertIs(self.lit(), want, age)
            self.now = stamp
        reader = self.reading()
        reader.boot_id = '0' * 8 + BOOT[8:]
        self.assertFalse(self.lit(reader))

    def test_a_record_not_written_by_root_is_ignored(self):
        """Here this user's files stand for root's. A reader that trusts only uid 0 (production)
        sees the same perfect record as somebody else's: forged, whatever it says."""
        self.publish()
        self.assertTrue(self.lit())
        self.assertFalse(self.lit(self.reading(owners={0})))
        self.assertFalse(self.lit(self.reading(owners={os.getuid() + 1})))

    def test_odd_files_are_not_evidence(self):
        good = json.dumps(self.publish()).encode()

        def replace(make):
            self.path.unlink(missing_ok=True)
            make()
            return self.lit()
        def plain(raw=good):
            self.path.write_bytes(raw)
            os.chmod(self.path, 0o644)
        self.assertTrue(replace(plain))
        elsewhere = Path(self.tmp.name) / 'elsewhere.json'
        elsewhere.write_bytes(good)
        os.chmod(elsewhere, 0o644)
        self.assertFalse(replace(lambda: self.path.symlink_to(elsewhere)))
        self.assertFalse(replace(lambda: os.link(elsewhere, self.path)))
        for mode in (0o664, 0o646):
            def loose():
                self.path.write_bytes(good)
                os.chmod(self.path, mode)
            self.assertFalse(replace(loose), oct(mode))
        self.assertFalse(replace(lambda: plain(good[:-1])))
        self.assertFalse(replace(lambda: plain(good + b' ' * 2000)))
        self.assertFalse(replace(lambda: self.path.mkdir()))
        self.path.rmdir()
        os.chmod(self.path.parent, 0o777)                                      # a directory anybody could swap the record in
        self.assertFalse(replace(plain))
        os.chmod(self.path.parent, 0o755)
        self.assertTrue(self.lit())

    def test_only_full_power_on_at_the_intended_level_counts(self):
        good = self.publish()
        now = dict(monotonic=self.now, boot_id=BOOT)
        self.assertTrue(I.panel_lit(good, **now))
        for change in ({'lit': False}, {'lit': 1}, {'mode': 'quiet'}, {'mode': 'predim'}, {'mode': 'off'}, {'power': 'off'}, {'power': 'unknown'}, {'power': 0},
                       {'brightness': 99}, {'brightness': 0, 'level': 0}, {'brightness': None}, {'brightness': True, 'level': True}, {'brightness': 101, 'level': 101},
                       {'schema': 2}, {'seq': 0}, {'seq': 1.0}, {'mono_ms': -1}, {'mono_ms': '1000000'}, {'valid_for_ms': 60000}, {'generation': 'x'},
                       {'boot_id': None}, {'extra': 1}):
            self.assertFalse(I.panel_lit(dict(good, **change), **now), change)
        for missing in good:
            self.assertFalse(I.panel_lit({k: v for k, v in good.items() if k != missing}, **now), missing)
        for power in ('absent', 'unknown'):   # lit claimed, but power was never positively read on
            self.assertFalse(I.panel_lit(dict(good, power=power), **now), power)
        for value in (None, [], 'lit', True):
            self.assertFalse(I.panel_lit(value, **now))

    def test_a_record_that_cannot_be_published_leaves_nothing_to_believe(self):
        self.publish()
        os.chmod(self.path.parent, 0o555)
        try:
            self.now += 10
            if os.getuid():
                self.assertIsNone(self.publish())
                self.assertTrue(self.publisher.failed)
            self.assertFalse(self.lit(), 'the old record only ages')
        finally:
            os.chmod(self.path.parent, 0o755)
        self.assertIsNotNone(self.publish())
        self.assertTrue(self.lit())


if __name__ == '__main__':
    unittest.main()
