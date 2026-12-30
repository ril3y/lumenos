#!/usr/bin/env python3
"""Write the UNSIGNED OS (image) channel file for one built A/B slot.

    make-os-channel.py (--candidate CANDIDATE [--archive-sha256 H] | --slot DIR) \\
        --version 1.2.0 --base-url https://.../download/v1.2.0/ \\
        [--notes notes.json | --changelog CHANGELOG.md] [--component ui=1.4.0 ...] \\
        [--channel stable] --out OUT

CANDIDATE is image/make-candidate.py's OUT. Its slot set is authenticated through the
archive (which must match --archive-sha256 when given, and candidate-descriptor.json's
archive and release_manifest_sha256 pins): the archived release-manifest.json's
image/ab-slot/* entries (format 1), or exact image/external-ab-slot.json pins (explicit format 2),
are what every flat CANDIDATE/ab-slot file must equal. (ab-slot-descriptor.json is informational only.)
The candidate's rootfs and kernel are what the channel offers. --slot DIR takes a bare
image/ab/build-slot.py output instead (Image, imx8mm-mirror.dtb, initrd, root.img, slot.json).
Every file is re-hashed and must equal slot.json. Optional --delta-dir arguments name
make-os-delta output; every recipe/pack and target is checked before signing and copied
as the exact optional signed delta references. OUT (new) receives:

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
import re
import shutil
import sys
import tarfile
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
ARCHIVED_SLOT = 'image/ab-slot/'      # where make-candidate's archive carries the slot set
# The notes library and the device updater each load lumenos-update: either's UpdateError.
ERRORS = (U.UpdateError, S.UpdateError)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def build(slot_dir, version, base_url, notes=None, components=None, channel_name='stable', delta_dirs=()):
    """Return (channel dict, slot.json bytes) after checking the slot directory."""
    slot_dir = Path(slot_dir)
    U.parse_version(version)
    if not base_url.startswith('https://') or not base_url.endswith('/'):
        raise U.UpdateError('--base-url must be https:// and end with /')
    slot_bytes = (slot_dir / 'slot.json').read_bytes()
    # The device's own slot.json rules (lumenos-os-update fetch_slot_manifest): a slot it would
    # refuse (zero-length or bool bytes, oversized, malformed rows) is never offered.
    slot = S.validate_slot_manifest(slot_bytes)
    # The version is a build-time property of the slot (build-slot --version): a channel can only
    # name the version the slot itself records, so the same bytes never carry two identities (an
    # installer-written factory slot and an OTA-installed one must compare the same).
    if slot.get('version') != version:
        raise U.UpdateError('--version %s is not the slot\'s recorded version %r (rebuild the slot with '
                            'build-system.sh --version %s)' % (version, slot.get('version'), version))
    files = slot['files']
    for name in SLOT_FILES:
        path = slot_dir / name
        if not path.is_file() or path.is_symlink():
            raise U.UpdateError('%s is missing from the slot directory' % name)
        if path.stat().st_size != files[name].get('bytes') or sha256(path) != files[name].get('sha256'):
            raise U.UpdateError('%s does not match slot.json' % name)
    target = {'rootfs': version}
    if isinstance(slot.get('kernel_release'), str):
        target['kernel'] = image_kernel_component(slot_dir/'Image',slot['kernel_release'])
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
    if delta_dirs:
        channel['delta'], _ = delta_artifacts(delta_dirs, files['root.img'])
    # The channel as the device parses it (signature aside), and the slot.json it pins.
    S.parse_channel(serialize(channel), LAYOUT)
    S.validate_slot_manifest(slot_bytes, channel['tag'], channel['version'])
    return channel, slot_bytes




def delta_artifacts(directories, target):
    """Recheck optional closure against the authenticated target before signing/publication."""
    if not 1 <= len(directories) <= 3:
        raise U.UpdateError('one to three delta directories required')
    bases, artifacts = [], {}
    try:
        for directory in map(Path, directories):
            raw = (directory / 'delta.json').read_bytes()
            S.D.need(len(raw) <= U.MAX_CHANNEL, 'delta offer file too large')
            value = S.D.offer(S.D.parse(raw))
            for row in value['bases']:
                expected = {'algorithm': S.D.ALGORITHM, 'base': {k: row[k] for k in ('bytes', 'sha256')},
                            'target': target, **{kind: {k: row[kind][k] for k in ('bytes', 'sha256')}
                                                for kind in ('recipe', 'pack')}}
                for kind in ('recipe', 'pack'):
                    ref, path = row[kind], directory / row[kind]['file']
                    S.D.need(path.is_file() and not path.is_symlink() and S.D.file_pin(path) == expected[kind],
                             'delta artifact differs from offer')
                    S.D.need(ref['file'] not in artifacts, 'duplicate delta artifact')
                    artifacts[ref['file']] = path
                S.D.validate((directory / row['recipe']['file']).read_bytes(), expected)
                S.D.need(row['recipe']['bytes'] + row['pack']['bytes'] < target['bytes'],
                         'delta is not smaller than full root')
                bases.append(row)
        return S.D.offer({'schema': 1, 'algorithm': S.D.ALGORITHM, 'file': 'root.img', 'bases': bases}), artifacts
    except S.D.RecipeError as exc:
        raise U.UpdateError(str(exc)) from exc


def validate_delta_files(value, directory, target):
    try:
        S.D.offer(value)
        directory = Path(directory)
        names = []
        for row in value['bases']:
            expected = {'algorithm': S.D.ALGORITHM, 'base': {k: row[k] for k in ('bytes', 'sha256')},
                        'target': target, **{kind: {k: row[kind][k] for k in ('bytes', 'sha256')}
                                            for kind in ('recipe', 'pack')}}
            for kind in ('recipe', 'pack'):
                ref, path = row[kind], directory / row[kind]['file']
                S.D.need(path.is_file() and not path.is_symlink() and S.D.file_pin(path) == expected[kind],
                         'delta artifact differs from signed offer')
                names.append(ref['file'])
            S.D.validate((directory / row['recipe']['file']).read_bytes(), expected)
        return names
    except S.D.RecipeError as exc:
        raise U.UpdateError(str(exc)) from exc

def image_kernel_component(path, release):
    """The built Image's banner, streamed without changing slot.json or channel schema."""
    banners=set();carry=b''
    with open(path,'rb') as source:
        while True:
            chunk=source.read(1<<20)
            if not chunk:break
            window=carry+chunk
            banners.update(m.decode('ascii','replace') for m in re.findall(rb'Linux version ([^\x00\n]{1,1024})[\x00\n]',window))
            carry=window[-1100:]
    banner=next(iter(banners)) if len(banners)==1 else ''
    if banner and banner.split()[0]!=release:
        raise U.UpdateError('Image kernel banner differs from slot.json kernel_release')
    return U.kernel_component(release,banner)

def serialize(channel):
    return (json.dumps(channel, indent=1, sort_keys=True) + '\n').encode()


def candidate_slot(candidate, archive_sha256=None):
    """The slot directory of a make-candidate output, authenticated through its archive:
    archive sha256 (the reviewed --archive-sha256 pin, which never changes when the
    descriptor's `published` flips, and candidate-descriptor.json's) -> release-manifest.json
    -> the image/ab-slot/* entries, which every flat CANDIDATE/ab-slot file must equal.
    ab-slot-descriptor.json is informational and not consulted for trust."""
    candidate = Path(candidate)
    raw = (candidate / 'candidate-descriptor.json').read_bytes()
    descriptor = U.strict_json(raw, 'candidate-descriptor.json')
    if type(descriptor.get('schema')) is int and descriptor['schema'] == 2:
        # Release tooling only: authenticate exact archive inventory/external metadata
        # and all flat sources. This does not teach any installer to accept format 2.
        import importlib.util
        spec = importlib.util.spec_from_file_location('release_statement', REPO/'image/make-release-statement.py')
        statement = importlib.util.module_from_spec(spec); spec.loader.exec_module(statement)
        try:
            slot_raw = statement._MC.FMT.read_small(candidate/'ab-slot/slot.json', 1024*1024)
            if len(slot_raw) > 1024*1024:
                raise ValueError('slot manifest exceeds bound')
            version = U.strict_json(slot_raw, 'slot.json').get('version')
            admitted = statement.build(candidate, version)
            if archive_sha256 is not None and admitted['archive']['sha256'] != archive_sha256:
                raise ValueError('candidate archive differs from the reviewed pin')
        except (ValueError, statement.Refused) as error:
            raise U.UpdateError(str(error)) from error
        return candidate/'ab-slot'
    if descriptor.get('schema') != 1 or descriptor.get('kind') != 'lumenos-generic-image-candidate':
        raise U.UpdateError('candidate-descriptor.json is not a schema-1 generic image candidate')
    asset = (descriptor.get('github') or {}).get('asset')
    if not isinstance(asset, str) or Path(asset).name != asset or not asset.endswith('.tar'):
        raise U.UpdateError('candidate-descriptor.json names no archive')
    archive = candidate / asset
    actual = sha256(archive)
    if archive_sha256 is not None and actual != archive_sha256:
        raise U.UpdateError('%s is not the pinned archive' % asset)
    if {'bytes': archive.stat().st_size, 'sha256': actual} != descriptor.get('archive'):
        raise U.UpdateError('%s is not the archive candidate-descriptor.json pins' % asset)
    with tarfile.open(archive, 'r:') as tar:
        manifest_raw = tar.extractfile('release-manifest.json').read()
    if hashlib.sha256(manifest_raw).hexdigest() != descriptor.get('release_manifest_sha256'):
        raise U.UpdateError('archived release-manifest.json is not the pinned one')
    listed = U.strict_json(manifest_raw, 'release-manifest.json').get('files') or {}
    slot_dir = candidate / 'ab-slot'
    for name in ('slot.json', *SLOT_FILES):
        want = listed.get(ARCHIVED_SLOT + name)
        if want is None:
            raise U.UpdateError('the candidate archive carries no A/B slot set (%s%s)' % (ARCHIVED_SLOT, name))
        path = slot_dir / name
        if path.is_symlink() or not path.is_file() or sha256(path) != want:
            raise U.UpdateError('ab-slot/%s is not the archived %s%s' % (name, ARCHIVED_SLOT, name))
    tag = (descriptor.get('github') or {}).get('tag')
    if U.strict_json((slot_dir / 'slot.json').read_bytes(), 'slot.json').get('tag') != tag:
        raise U.UpdateError('slot.json tag differs from the candidate tag %r' % (tag,))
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
    ap.add_argument('--archive-sha256', help="reviewed pin for CANDIDATE's archive (make-candidate archive_sha256)")
    ap.add_argument('--version', required=True)
    ap.add_argument('--base-url', required=True)
    group = ap.add_mutually_exclusive_group()
    group.add_argument('--notes', type=Path, help='notes JSON {"title", "items"}')
    group.add_argument('--changelog', type=Path, help='take notes from this Markdown changelog')
    ap.add_argument('--component', action='append', type=parse_component, default=[])
    ap.add_argument('--channel', default='stable', choices=('stable', 'beta'))
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--delta-dir', type=Path, action='append', default=[], help='make-os-delta output, at most three bases')
    a = ap.parse_args(argv)
    try:
        notes = (N.load_notes(a.notes) if a.notes else
                 N.from_changelog(a.changelog.read_text(), a.version) if a.changelog else None)
        components = dict(a.component)
        if len(components) != len(a.component):
            raise U.UpdateError('a component is given twice')
        if a.archive_sha256 and not a.candidate:
            raise U.UpdateError('--archive-sha256 applies to --candidate')
        slot_dir = candidate_slot(a.candidate, a.archive_sha256) if a.candidate else a.slot
        channel, slot_bytes = build(slot_dir, a.version, a.base_url, notes, components, a.channel, a.delta_dir)
        a.out.mkdir()
        try:
            name = 'image-%s.json' % a.channel
            (a.out / name).write_bytes(serialize(channel))
            (a.out / 'slot.json').write_bytes(slot_bytes)
            if a.delta_dir:
                _, artifacts = delta_artifacts(a.delta_dir, S.validate_slot_manifest(slot_bytes)['files']['root.img'])
                for artifact_name, source in artifacts.items():
                    shutil.copyfile(source, a.out / artifact_name)
                validate_delta_files(channel['delta'], a.out, S.validate_slot_manifest(slot_bytes)['files']['root.img'])
        except BaseException:
            shutil.rmtree(a.out, ignore_errors=True)
            raise
    except (*ERRORS, OSError, KeyError, tarfile.TarError) as exc:
        print('make-os-channel: %s' % exc, file=sys.stderr)
        return 1
    print(json.dumps({'channel': str(a.out / name), 'version': a.version,
                      'components': channel['components'], 'notes': bool(notes)}, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
