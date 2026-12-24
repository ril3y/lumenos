#!/usr/bin/env python3
"""Write the UNSIGNED OS (image) channel file for one built A/B slot.

    make-os-channel.py --slot DIR --version 1.2.0 --base-url https://.../download/v1.2.0/ \\
        [--notes notes.json | --changelog CHANGELOG.md] [--component ui=1.4.0 ...] \\
        [--channel stable] --out OUT

DIR is image/ab/build-slot.py output: Image, imx8mm-mirror.dtb, initrd, root.img, slot.json.
Every file is re-hashed and must equal slot.json. OUT (new) receives:

    image-<channel>.json   the channel file to sign, pinning slot.json by sha256
    slot.json              byte-identical copy (the manifest the channel pins)

Publish OUT's two files plus the four slot files under --base-url, after signing:

    ssh-keygen -Y sign -f KEY -n lumenos-update OUT/image-stable.json   # -> .sig

(the release workflow's existing signing step; this tool never sees a key).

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
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LAYOUT = 'ab-1'
SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


N = load('lumenos_release_notes', REPO / 'scripts/release-notes.py')
U = N.U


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
    slot = U.strict_json(slot_bytes, 'slot.json')
    files = slot.get('files') or {}
    if slot.get('schema') != 1 or slot.get('layout') != LAYOUT or not isinstance(slot.get('tag'), str):
        raise U.UpdateError('slot.json is not a schema-1 %s slot with a tag' % LAYOUT)
    if sorted(files) != sorted(SLOT_FILES):
        raise U.UpdateError('slot.json must list exactly %s' % ', '.join(SLOT_FILES))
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
    return channel, slot_bytes


def parse_component(text):
    name, sep, version = text.partition('=')
    if not sep:
        raise argparse.ArgumentTypeError('expected NAME=VERSION')
    return name, version


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--slot', required=True, type=Path)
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
        channel, slot_bytes = build(a.slot, a.version, a.base_url, notes, components, a.channel)
        a.out.mkdir()
        try:
            name = 'image-%s.json' % a.channel
            (a.out / name).write_text(json.dumps(channel, indent=1, sort_keys=True) + '\n')
            (a.out / 'slot.json').write_bytes(slot_bytes)
        except BaseException:
            shutil.rmtree(a.out, ignore_errors=True)
            raise
    except (U.UpdateError, OSError) as exc:
        print('make-os-channel: %s' % exc, file=sys.stderr)
        return 1
    print(json.dumps({'channel': str(a.out / name), 'version': a.version,
                      'components': channel['components'], 'notes': bool(notes)}, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
