#!/usr/bin/env python3
"""Write the UNSIGNED OS (image) channel file for one built A/B slot.

    make-os-channel.py (--candidate CANDIDATE [--ab-slot-descriptor-sha256 H] | --slot DIR) \\
        --version 1.2.0 --base-url https://.../download/v1.2.0/ \\
        [--notes notes.json | --changelog CHANGELOG.md] [--component ui=1.4.0 ...] \\
        [--channel stable] --out OUT

CANDIDATE is image/make-candidate.py's OUT: its ab-slot-descriptor.json pins slot.json and
the four slot files by sha256 (and must itself match --ab-slot-descriptor-sha256 when
given), and its ab-slot/ directory is the slot. The candidate's rootfs and kernel are
what the channel offers. --slot DIR takes a bare image/ab/build-slot.py output instead
(Image, imx8mm-mirror.dtb, initrd, root.img, slot.json).
Every file is re-hashed and must equal slot.json. OUT (new) receives:

    image-<channel>.json   the channel file to sign, pinning slot.json by sha256
    slot.json              byte-identical copy (the manifest the channel pins)

Publish OUT's two files plus the four slot files under --base-url, after signing:

    ssh-keygen -Y sign -f KEY -n lumenos-os-update OUT/image-stable.json   # -> .sig

(the OS channel's own namespace: a UI channel is signed with -n lumenos-update, and the device
refuses either signature in the other's place; this tool never sees a key).

components: kernel comes from slot.json's kernel_release and rootfs is --version, unless
given; ui and gpu only when given (--component NAME=VERSION). Notes come from a notes JSON
file or the changelog's `## <version>` section (scripts/release-notes.py). Everything is
checked with the device updater's own validators before anything is written.
"""
import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


N = load('lumenos_release_notes', REPO / 'scripts/release-notes.py')
U = N.U


def device_updater():
    """The device's own OS updater (services/lumenos-ab/lumenos-os-update), for its pure
    validators. Its library paths point at this checkout while it loads; nothing on the
    host is read or written by loading it."""
    env = {'LUMENOS_UPDATE_LIB': str(REPO / 'services/lumenos-update/lumenos-update'),
           'LUMENOS_ABCTL_LIB': str(REPO / 'services/lumenos-ab/lumenos-abctl')}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        return load('lumenos_os_update_release', REPO / 'services/lumenos-ab/lumenos-os-update')
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


S = device_updater()
LAYOUT, SLOT_FILES = S.LAYOUT, S.SLOT_FILES
# The notes library and the device updater each load lumenos-update: either's UpdateError.
ERRORS = (U.UpdateError, S.UpdateError)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def build(slot_dir, version, base_url, notes=None, components=None, channel_name='stable'):
    """Return (channel dict, slot.json bytes) after checking the slot directory."""
    slot_dir = Path(slot_dir)
    U.parse_version(version)
    if not base_url.startswith('https://') or not base_url.endswith('/'):
        raise U.UpdateError('--base-url must be https:// and end with /')
    slot_bytes = (slot_dir / 'slot.json').read_bytes()
    # The device's own slot.json rules (lumenos-os-update fetch_slot_manifest): a slot it would
    # refuse (zero-length or bool bytes, oversized, malformed rows) is never offered.
    slot = S.validate_slot_manifest(slot_bytes)
    files = slot['files']
    for name in SLOT_FILES:
        path = slot_dir / name
        if not path.is_file() or path.is_symlink():
            raise U.UpdateError('%s is missing from the slot directory' % name)
        if path.stat().st_size != files[name].get('bytes') or sha256(path) != files[name].get('sha256'):
            raise U.UpdateError('%s does not match slot.json' % name)
    target = {'rootfs': version}
    if isinstance(slot.get('kernel_release'), str):
        target['kernel'] = slot['kernel_release']
    target.update(components or {})
    channel = {
        'schema': 1,
        'channel': channel_name,
        'component': 'os',
        'version': version,
        'layout': LAYOUT,
        'tag': slot['tag'],
        'base_url': base_url,
        'slot': {'url': base_url + 'slot.json', 'bytes': len(slot_bytes),
                 'sha256': hashlib.sha256(slot_bytes).hexdigest()},
        'components': U.release_components(target),
    }
    if notes is not None:
        channel['notes'] = U.release_notes(notes)
    # The channel as the device parses it (signature aside), and the slot.json it pins.
    S.parse_channel(serialize(channel), LAYOUT)
    S.validate_slot_manifest(slot_bytes, channel['tag'])
    return channel, slot_bytes


def serialize(channel):
    return (json.dumps(channel, indent=1, sort_keys=True) + '\n').encode()


def candidate_slot(candidate, pinned_sha256=None):
    """The slot directory of a make-candidate output, after checking ab-slot-descriptor.json."""
    candidate = Path(candidate)
    raw = (candidate / 'ab-slot-descriptor.json').read_bytes()
    if pinned_sha256 is not None and hashlib.sha256(raw).hexdigest() != pinned_sha256:
        raise U.UpdateError('ab-slot-descriptor.json is not the pinned one')
    ab = U.strict_json(raw, 'ab-slot-descriptor.json')
    if ab.get('schema') != 1 or ab.get('kind') != 'lumenos-ab-slot-candidate' or ab.get('layout') != LAYOUT:
        raise U.UpdateError('ab-slot-descriptor.json is not a schema-1 %s slot candidate' % LAYOUT)
    slot = ab.get('slot') or {}
    slot_dir = candidate / 'ab-slot'
    pinned = slot.get('slot_json') or {}
    slot_bytes = (slot_dir / 'slot.json').read_bytes()
    if pinned != {'bytes': len(slot_bytes), 'sha256': hashlib.sha256(slot_bytes).hexdigest()}:
        raise U.UpdateError('slot.json is not the one ab-slot-descriptor.json pins')
    listed = U.strict_json(slot_bytes, 'slot.json')
    if listed.get('files') != slot.get('files') or listed.get('tag') != slot.get('tag') \
            or listed.get('tag') != (ab.get('candidate') or {}).get('tag'):
        raise U.UpdateError('slot.json files/tag differ from ab-slot-descriptor.json')
    return slot_dir


def parse_component(text):
    name, sep, version = text.partition('=')
    if not sep:
        raise argparse.ArgumentTypeError('expected NAME=VERSION')
    return name, version


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument('--candidate', type=Path, help='image/make-candidate.py output directory')
    source.add_argument('--slot', type=Path, help='a bare image/ab/build-slot.py output directory')
    ap.add_argument('--ab-slot-descriptor-sha256', help='reviewed pin for CANDIDATE/ab-slot-descriptor.json')
    ap.add_argument('--version', required=True)
    ap.add_argument('--base-url', required=True)
    group = ap.add_mutually_exclusive_group()
    group.add_argument('--notes', type=Path, help='notes JSON {"title", "items"}')
    group.add_argument('--changelog', type=Path, help='take notes from this Markdown changelog')
    ap.add_argument('--component', action='append', type=parse_component, default=[])
    ap.add_argument('--channel', default='stable', choices=('stable', 'beta'))
    ap.add_argument('--out', required=True, type=Path)
    a = ap.parse_args(argv)
    try:
        notes = (N.load_notes(a.notes) if a.notes else
                 N.from_changelog(a.changelog.read_text(), a.version) if a.changelog else None)
        components = dict(a.component)
        if len(components) != len(a.component):
            raise U.UpdateError('a component is given twice')
        if a.ab_slot_descriptor_sha256 and not a.candidate:
            raise U.UpdateError('--ab-slot-descriptor-sha256 applies to --candidate')
        slot_dir = candidate_slot(a.candidate, a.ab_slot_descriptor_sha256) if a.candidate else a.slot
        channel, slot_bytes = build(slot_dir, a.version, a.base_url, notes, components, a.channel)
        a.out.mkdir()
        try:
            name = 'image-%s.json' % a.channel
            (a.out / name).write_bytes(serialize(channel))
            (a.out / 'slot.json').write_bytes(slot_bytes)
        except BaseException:
            shutil.rmtree(a.out, ignore_errors=True)
            raise
    except (*ERRORS, OSError) as exc:
        print('make-os-channel: %s' % exc, file=sys.stderr)
        return 1
    print(json.dumps({'channel': str(a.out / name), 'version': a.version,
                      'components': channel['components'], 'notes': bool(notes)}, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
