"""scripts/make-os-channel.py and scripts/release-notes.py: release-side notes and OS channel files."""
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_lumenos_os_update as device  # noqa: E402  (same fixtures as the device updater tests)

ROOT = Path(__file__).resolve().parents[1]
BASE = device.BASE


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


MAKE = load('make_os_channel', ROOT / 'scripts/make-os-channel.py')
NOTES = MAKE.N

CHANGELOG = """# Changelog

## 1.2.0 - Quieter nights (2026-12-24)

- Display dims after 22:00
- Wi-Fi reconnects after the router restarts,
  without a reboot
* Camera starts faster

### Fixed
- Clock no longer drifts

## 1.1.0

- older
"""


class ReleaseNotes(unittest.TestCase):
    def test_changelog_section_becomes_validated_notes(self):
        notes = NOTES.from_changelog(CHANGELOG, '1.2.0')
        self.assertEqual(notes, {'title': 'Quieter nights', 'items': [
            'Display dims after 22:00', 'Wi-Fi reconnects after the router restarts, without a reboot',
            'Camera starts faster', 'Clock no longer drifts']})
        self.assertEqual(NOTES.from_changelog('## [v1.1.0] - 2026-12-01\n- a\n', '1.1.0'),
                         {'title': 'LumenOS 1.1.0', 'items': ['a']})
        self.assertEqual(NOTES.from_changelog(CHANGELOG, '1.1.0', title='Older')['items'], ['older'])

    def test_changelog_refusals(self):
        with self.assertRaisesRegex(NOTES.U.UpdateError, 'no "## 1.3.0" section'):
            NOTES.from_changelog(CHANGELOG, '1.3.0')
        with self.assertRaises(NOTES.U.UpdateError):
            NOTES.from_changelog('## 1.0.0\n- ' + 'x' * 161 + '\n', '1.0.0')
        with self.assertRaises(NOTES.U.UpdateError):
            NOTES.from_changelog('## 1.0.0\n' + '- x\n' * 21, '1.0.0')

    def test_add_puts_notes_into_an_unsigned_channel_only(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        channel = tmp / 'ui-stable.json'
        channel.write_text(json.dumps({'schema': 1, 'component': 'ui', 'version': '1.4.0'}))
        (tmp / 'notes.json').write_text(json.dumps({'title': 'New face', 'items': ['Bigger clock']}))
        self.assertEqual(NOTES.main(['add', str(channel), '--notes', str(tmp / 'notes.json')]), 0)
        self.assertEqual(json.loads(channel.read_text())['notes'], {'title': 'New face', 'items': ['Bigger clock']})
        (tmp / 'bad.json').write_text(json.dumps({'title': 'x', 'href': 'https://x'}))
        self.assertEqual(NOTES.main(['add', str(channel), '--notes', str(tmp / 'bad.json')]), 1)
        Path(str(channel) + '.sig').write_text('sig')
        self.assertEqual(NOTES.main(['add', str(channel), '--notes', str(tmp / 'notes.json')]), 1,
                         'notes go in before signing')


@unittest.skipIf(shutil.which('ssh-keygen') is None, 'ssh-keygen missing')
class MakeOsChannel(device.OsUpdate):
    """Reuses the device fixtures; only the tests below run (the inherited ones are disabled)."""

    def make_slot(self, version='1.1.0'):
        slot_dir = self.tmp / 'slot'
        slot_dir.mkdir()
        files = {name: ('%s %s\n' % (name, version)).encode() * 100 for name in self.m.SLOT_FILES}
        for name, data in files.items():
            (slot_dir / name).write_bytes(data)
        slot = {'schema': 1, 'layout': 'ab-1', 'tag': 'lumenos-' + version, 'kernel_release': '6.18.3-lumenos-ab1',
                'version': version,
                'files': {n: {'sha256': hashlib.sha256(d).hexdigest(), 'bytes': len(d)} for n, d in files.items()}}
        (slot_dir / 'slot.json').write_text(json.dumps(slot, indent=2, sort_keys=True) + '\n')
        return slot_dir, files

    def test_kernel_build_number_comes_from_the_built_image_without_new_wire_fields(self):
        folder,files=self.make_slot()
        image=files['Image']+b'\x00Linux version 6.18.3-lumenos-ab1 (builder) #2 SMP PREEMPT\x00'
        (folder/'Image').write_bytes(image)
        slot=json.loads((folder/'slot.json').read_bytes())
        slot['files']['Image']={'bytes':len(image),'sha256':hashlib.sha256(image).hexdigest()}
        (folder/'slot.json').write_text(json.dumps(slot))
        channel,_=MAKE.build(folder,'1.1.0',BASE)
        self.assertEqual(channel['components']['kernel'],'6.18.3-lumenos-ab1+build.2')
        self.assertEqual(set(channel['components']),{'kernel','rootfs'})
        self.assertEqual(MAKE.U.release_components(channel['components']),channel['components'])
        with self.assertRaisesRegex(MAKE.U.UpdateError,'banner differs'):
            MAKE.image_kernel_component(folder/'Image','6.18.4-lumenos-ab1')

    def run_make(self, *args):
        err = io.StringIO()
        real, sys.stderr = sys.stderr, err
        try:
            code = MAKE.main(list(args))
        finally:
            sys.stderr = real
        return code, err.getvalue()

    def test_made_channel_signed_with_a_throwaway_key_is_accepted_by_the_device(self):
        slot_dir, files = self.make_slot()
        (self.tmp / 'CHANGELOG.md').write_text(CHANGELOG.replace('1.2.0', '1.1.0', 1).replace('## 1.1.0\n\n- older\n', ''))
        out = self.tmp / 'out'
        code, err = self.run_make('--slot', str(slot_dir), '--version', '1.1.0', '--base-url', BASE,
                                  '--changelog', str(self.tmp / 'CHANGELOG.md'), '--component', 'ui=1.4.0',
                                  '--out', str(out))
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(sorted(p.name for p in out.iterdir()), ['image-stable.json', 'slot.json'])
        body = (out / 'image-stable.json').read_bytes()
        channel = json.loads(body)
        self.assertEqual(channel['components'], {'kernel': '6.18.3-lumenos-ab1', 'rootfs': '1.1.0', 'ui': '1.4.0'})
        self.assertEqual(channel['notes']['title'], 'Quieter nights')
        self.blobs.update({device.CHANNEL: body, device.CHANNEL + '.sig': self.sign(body),
                           BASE + 'slot.json': (out / 'slot.json').read_bytes()})
        self.blobs.update({BASE + name: data for name, data in files.items()})
        self.assertEqual(self.apply(reboot=False), 'staged')
        doc = json.loads((self.tmp / 'userdata/os-update/status.json').read_text())
        self.assertEqual((doc['available'], doc['notes'], doc['components'][2]),
                         ('1.1.0', channel['notes'], {'name': 'ui', 'from': None, 'to': '1.4.0'}))

    def make_candidate(self):
        """A real image/make-candidate.py output (real package-system and package-download)."""
        import test_make_candidate as candidate
        work = candidate.build_work(self.tmp / 'work', version='1.1.0')
        out = self.tmp / 'candidate'
        result = candidate.MC.make(work, out, None, 'ril3y/lumenos', candidate.COMMIT)
        return out, result

    def test_channel_from_a_candidate_slot_set_is_staged_by_the_device(self):
        candidate, result = self.make_candidate()
        out = self.tmp / 'out'
        code, err = self.run_make('--candidate', str(candidate), '--archive-sha256',
                                  result['archive_sha256'], '--version', '1.1.0', '--base-url', BASE,
                                  '--out', str(out))
        self.assertEqual((code, err), (0, ''))
        body = (out / 'image-stable.json').read_bytes()
        channel = json.loads(body)
        ab = json.loads((candidate / 'ab-slot-descriptor.json').read_text())
        self.assertEqual(channel['slot']['sha256'], ab['slot']['slot_json']['sha256'])
        self.assertEqual(channel['slot']['sha256'], ab['archive_members']['image/ab-slot/slot.json']['sha256'])
        self.assertEqual((channel['tag'], channel['components']['kernel']), (ab['slot']['tag'], ab['slot']['kernel_release']))
        self.blobs.update({device.CHANNEL: body, device.CHANNEL + '.sig': self.sign(body),
                           BASE + 'slot.json': (out / 'slot.json').read_bytes()})
        self.blobs.update({BASE + name: (candidate / 'ab-slot' / name).read_bytes() for name in self.m.SLOT_FILES})
        self.assertEqual(self.apply(reboot=False), 'staged')

    def test_candidate_slot_refusals(self):
        candidate, result = self.make_candidate()
        args = ['--version', '1.1.0', '--base-url', BASE, '--out', str(self.tmp / 'out')]

        def refused(message, *source):
            code, err = self.run_make(*(source or ('--candidate', str(candidate))), *args)
            self.assertEqual(code, 1)
            self.assertIn(message, err)
            self.assertFalse((self.tmp / 'out').exists())
        refused('not the pinned archive', '--candidate', str(candidate), '--archive-sha256', '0' * 64)
        # The informational descriptor carries no trust: editing it changes nothing.
        ab = candidate / 'ab-slot-descriptor.json'
        ab.write_text(ab.read_text().replace('"layout"', '"layout" ', 1))
        for name in ('slot.json', 'root.img'):
            with self.subTest(flat=name):
                path = candidate / 'ab-slot' / name
                original = path.read_bytes()
                path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                refused('ab-slot/%s is not the archived image/ab-slot/%s' % (name, name))
                path.write_bytes(original)
        archive = next(candidate.glob('*.tar'))
        original = archive.read_bytes()
        archive.write_bytes(original[:-1] + b'\1')
        refused('is not the archive candidate-descriptor.json pins')
        archive.write_bytes(original)
        refused('applies to --candidate', '--slot', str(candidate / 'ab-slot'), '--archive-sha256',
                result['archive_sha256'])
        # publish-candidate.sh flips github.published, changing the descriptor's bytes, not the archive pin.
        desc = candidate / 'candidate-descriptor.json'
        doc = json.loads(desc.read_text())
        doc['github']['published'] = True
        desc.write_text(json.dumps(doc, indent=2, sort_keys=True) + '\n')
        self.assertEqual(self.run_make('--candidate', str(candidate), '--archive-sha256', result['archive_sha256'],
                                       *args)[0], 0)

    def test_refuses_a_slot_that_does_not_match_its_manifest(self):
        slot_dir, _ = self.make_slot()
        (slot_dir / 'initrd').write_bytes(b'changed')
        code, err = self.run_make('--slot', str(slot_dir), '--version', '1.1.0', '--base-url', BASE,
                                  '--out', str(self.tmp / 'out'))
        self.assertEqual(code, 1)
        self.assertIn('initrd does not match slot.json', err)
        self.assertFalse((self.tmp / 'out').exists())

    def test_the_channel_version_is_the_one_the_slot_records(self):
        slot_dir, _ = self.make_slot('1.1.0')
        code, err = self.run_make('--slot', str(slot_dir), '--version', '1.2.0', '--base-url', BASE,
                                  '--out', str(self.tmp / 'out'))
        self.assertEqual(code, 1)
        self.assertIn("not the slot's recorded version '1.1.0'", err)
        self.assertFalse((self.tmp / 'out').exists())
        slot = json.loads((slot_dir / 'slot.json').read_text())
        del slot['version']                      # an unversioned slot cannot be published at all
        (slot_dir / 'slot.json').write_text(json.dumps(slot))
        code, err = self.run_make('--slot', str(slot_dir), '--version', '1.1.0', '--base-url', BASE,
                                  '--out', str(self.tmp / 'out'))
        self.assertEqual(code, 1)
        self.assertIn('recorded version None', err)

    def test_refuses_bad_inputs(self):
        slot_dir, _ = self.make_slot()
        (self.tmp / 'bad-notes.json').write_text(json.dumps({'title': 'x', 'items': ['<b>ok</b>', 'two\nlines']}))
        cases = [('--base-url', 'http://insecure.test/'), ('--version', 'latest'),
                 ('--component', 'bootloader=1'), ('--notes', str(self.tmp / 'bad-notes.json'))]
        for flag, value in cases:
            with self.subTest(flag=flag):
                args = {'--slot': str(slot_dir), '--version': '1.1.0', '--base-url': BASE,
                        '--out': str(self.tmp / 'out')}
                args[flag] = value
                code, err = self.run_make(*[x for kv in args.items() for x in kv])
                self.assertEqual(code, 1, err)
                self.assertFalse((self.tmp / 'out').exists())


    def test_zero_length_slot_files_are_refused_like_the_device_does(self):
        slot_dir, _ = self.make_slot()
        empty = hashlib.sha256(b'').hexdigest()
        slot = json.loads((slot_dir / 'slot.json').read_text())
        for name in self.m.SLOT_FILES:
            (slot_dir / name).write_bytes(b'')
            slot['files'][name] = {'bytes': 0, 'sha256': empty}
        (slot_dir / 'slot.json').write_text(json.dumps(slot))
        code, err = self.run_make('--slot', str(slot_dir), '--version', '1.1.0', '--base-url', BASE,
                                  '--out', str(self.tmp / 'out'))
        self.assertEqual(code, 1)
        self.assertIn('malformed', err)
        self.assertFalse((self.tmp / 'out').exists())
        with self.assertRaisesRegex(self.m.UpdateError, 'malformed'):
            self.m.validate_slot_manifest((slot_dir / 'slot.json').read_bytes())

    def test_producer_and_device_share_the_slot_manifest_verdict(self):
        """Every slot.json the device refuses, the producer refuses, from the same function."""
        self.assertEqual(MAKE.S.validate_slot_manifest.__code__.co_filename, MAKE.S.__file__)
        self.assertEqual(Path(MAKE.S.__file__), ROOT / 'services/lumenos-ab/lumenos-os-update')
        good = {'schema': 1, 'layout': 'ab-1', 'tag': 't',
                'files': {n: {'bytes': 10, 'sha256': 'a' * 64} for n in self.m.SLOT_FILES}}
        for case, raw in device.SLOT_MANIFEST_REFUSALS(good, self.m):
            with self.subTest(case=case):
                channel = {'slot': {'url': BASE + 'slot.json', 'sha256': hashlib.sha256(raw).hexdigest()},
                           'tag': 't'}
                with self.assertRaises(self.m.UpdateError) as on_device:
                    self.m.fetch_slot_manifest(channel, lambda url, limit: raw)
                if case == 'other tag':
                    continue        # the producer takes its tag from slot.json; only the device has another
                slot_dir = self.tmp / 'case'
                shutil.rmtree(slot_dir, ignore_errors=True)
                slot_dir.mkdir()
                (slot_dir / 'slot.json').write_bytes(raw)
                with self.assertRaises(MAKE.ERRORS) as in_producer:
                    MAKE.build(slot_dir, '1.1.0', BASE)
                # Refused by the same rule, before any slot file is looked at.
                self.assertEqual(str(in_producer.exception), str(on_device.exception))
        raw = json.dumps(good).encode()
        self.assertEqual(MAKE.S.validate_slot_manifest(raw), self.m.validate_slot_manifest(raw, 't'))

    def test_trailing_newline_versions_are_refused(self):
        slot_dir, _ = self.make_slot()
        for kw in ({'version': '1.1.0\n'}, {'components': {'kernel': '1.0\n'}}, {'components': {'ui': '1.4.0\n'}}):
            with self.subTest(kw=kw):
                args = {'version': '1.1.0', **kw}
                with self.assertRaises(MAKE.ERRORS):
                    MAKE.build(slot_dir, args['version'], BASE, components=args.get('components'))
        with self.assertRaises(MAKE.ERRORS):
            MAKE.U.release_components({'kernel': '1.0\n'})
        with self.assertRaises(MAKE.ERRORS):
            MAKE.S.U.release_components({'kernel': '1.0\n'})

    def test_channel_signed_in_the_ui_namespace_is_refused_by_the_device(self):
        slot_dir, files = self.make_slot()
        out = self.tmp / 'out'
        self.assertEqual(self.run_make('--slot', str(slot_dir), '--version', '1.1.0', '--base-url', BASE,
                                       '--out', str(out))[0], 0)
        body = (out / 'image-stable.json').read_bytes()
        self.blobs.update({device.CHANNEL: body, device.CHANNEL + '.sig': self.sign(body, namespace='lumenos-update'),
                           BASE + 'slot.json': (out / 'slot.json').read_bytes()})
        self.blobs.update({BASE + name: data for name, data in files.items()})
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.apply(reboot=False)
        self.blobs[device.CHANNEL + '.sig'] = self.sign(body)
        self.assertEqual(self.apply(reboot=False), 'staged')


# Only the MakeOsChannel tests above run here; the device tests run in their own module.
for _name in [n for n in dir(device.OsUpdate) if n.startswith('test_')]:
    if _name not in MakeOsChannel.__dict__:
        setattr(MakeOsChannel, _name, None)


if __name__ == '__main__':
    unittest.main()
