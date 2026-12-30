#!/usr/bin/env python3
"""Make and sign the OS channel for a candidate, offline, and prove the device would accept it.

    prepare-os-release.py WORK --version 1.2.0 --key KEY (--notes notes.json | --changelog CHANGELOG.md)
                          [--signers services/lumenos-update/allowed_signers] --out OUT

WORK is image/make-candidate.py's OUT, built with build-system.sh --version 1.2.0 (its slot.json records
that version; make-os-channel refuses any other). The channel's --base-url is the download URL of the
release image/publish-candidate.sh will create for WORK's tag, so the channel and the slot files it names
are published together. A version with a prerelease part (1.2.0-beta.1) makes image-beta.json; a
release makes image-stable.json, the file devices poll at releases/latest/download/. 0.0.0-dev.* is
refused: it is a development build's placeholder identity, never a release.

Optional --delta-dir arguments include exact signed recipe/pack references in OUT.
OUT (new) receives image-<channel>.json, its .sig (ssh-keygen -Y sign, namespace lumenos-os-update)
and slot.json. Before anything is reported, the signature is verified with the device's own
verify_signature against --signers (the allowed_signers shipped in the image) and the body is parsed
with the device's own parse_channel. KEY is read only by ssh-keygen, never by this script.
Then: LUMENOS_OS_CHANNEL_DIR=OUT image/publish-candidate.sh WORK NOTES_FILE (outward-facing).
"""
import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
SIGNERS = REPO / 'services/lumenos-update/allowed_signers'
NAMESPACE = 'lumenos-os-update'


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(REPO / path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def channel_for(version):
    if version.startswith('0.0.0-dev.'):
        raise ValueError('0.0.0-dev.* is a development build identity, not a release: rebuild with '
                         'build-system.sh --version X.Y.Z')
    return 'beta' if '-' in version else 'stable'


def prepare(work, version, key, out, notes=None, changelog=None, signers=SIGNERS, delta_dirs=()):
    work, out = Path(work), Path(out)
    device = load('prepare_os_channel_tool', 'scripts/make-os-channel.py').S   # its library paths: this checkout
    device.U.parse_version(version)
    channel = channel_for(version)
    desc = json.loads((work / 'candidate-descriptor.json').read_text())
    repo, tag, archive_sha = desc['github']['repository'], desc['github']['tag'], desc['archive']['sha256']
    base_url = 'https://github.com/%s/releases/download/%s/' % (repo, tag)
    cmd = [sys.executable, '-I', str(REPO / 'scripts/make-os-channel.py'), '--candidate', str(work),
           '--archive-sha256', archive_sha, '--version', version, '--base-url', base_url,
           '--channel', channel, '--out', str(out)]
    for directory in delta_dirs:
        cmd += ['--delta-dir', str(directory)]
    if notes is not None:
        cmd += ['--notes', str(notes)]
    if changelog is not None:
        cmd += ['--changelog', str(changelog)]
    made = subprocess.run(cmd, capture_output=True, text=True)
    if made.returncode != 0:
        raise ValueError('make-os-channel refused: ' + made.stderr.strip())
    body_path = out / ('image-%s.json' % channel)
    signed = subprocess.run(['ssh-keygen', '-Y', 'sign', '-q', '-f', str(key), '-n', NAMESPACE, str(body_path)],
                            capture_output=True, text=True)
    if signed.returncode != 0:
        raise ValueError('signing failed: ' + signed.stderr.strip())
    body = body_path.read_bytes()
    signature = Path(str(body_path) + '.sig').read_bytes()
    device.U.verify_signature(body, signature, Path(signers), NAMESPACE)   # what the Mirror checks
    parsed = device.parse_channel(body, device.LAYOUT)
    if (parsed['version'], parsed.get('base_url')) != (version, base_url):
        raise ValueError('channel does not name %s at %s' % (version, base_url))
    return {'channel': channel, 'file': body_path.name, 'version': version, 'tag': tag, 'repository': repo,
            'base_url': base_url}


def check_dir(out, work, signers=SIGNERS, archive_sha256=None):
    """publish-candidate.sh's gate, standalone: OUT holds exactly one signed channel (image-stable.json
    or image-beta.json, its .sig, slot.json) that installs from THIS candidate's release, checked as
    the device would. Returns the channel file name.

    - WORK's slot set is re-authenticated through its archive (make-os-channel candidate_slot: the
      descriptor's archive pin -> release-manifest.json -> every flat ab-slot file), not trusted flat;
    - the signature verifies (namespace lumenos-os-update) and the body parses (parse_channel);
    - channel base_url and slot.url are exactly this release's download URL and URL + slot.json;
    - channel tag is the candidate tag; channel slot sha256 is this slot.json; OUT/slot.json is it;
    - slot.json records a version (no legacy omission) and the device's validate_slot_manifest
      accepts it for the channel's tag and version;
    - the channel field, file name and version agree (release -> stable, prerelease -> beta)."""
    out, work = Path(out), Path(work)
    tool = load('prepare_os_channel_tool', 'scripts/make-os-channel.py')
    device = tool.S
    names = sorted(p.name for p in out.iterdir())
    chan = [n for n in names if n in ('image-stable.json', 'image-beta.json')]
    if len(chan) != 1:
        raise ValueError('channel dir must hold exactly image-<stable|beta>.json, its .sig and slot.json: %s' % names)
    for name in names:
        if (out / name).is_symlink() or not (out / name).is_file():
            raise ValueError('channel dir entry is not a regular file: ' + name)
    slot_dir = tool.candidate_slot(work, archive_sha256)           # archive-authenticated slot set
    desc = json.loads((work / 'candidate-descriptor.json').read_text())
    tag = desc['github']['tag']
    base_url = 'https://github.com/%s/releases/download/%s/' % (desc['github']['repository'], tag)
    body = (out / chan[0]).read_bytes()
    device.U.verify_signature(body, (out / (chan[0] + '.sig')).read_bytes(), Path(signers), NAMESPACE)
    channel = device.parse_channel(body, device.LAYOUT)
    slot = (slot_dir / 'slot.json').read_bytes()
    if channel['base_url'] != base_url or channel['slot']['url'] != base_url + 'slot.json':
        raise ValueError('channel does not install from this release (%s)' % base_url)
    if channel['tag'] != tag:
        raise ValueError('channel tag %r is not the candidate tag %r' % (channel['tag'], tag))
    if channel['slot']['sha256'] != hashlib.sha256(slot).hexdigest() or (out / 'slot.json').read_bytes() != slot:
        raise ValueError('channel is not for this candidate\'s slot.json')
    manifest = device.validate_slot_manifest(slot, channel['tag'], channel['version'])
    if manifest.get('version') != channel['version']:
        raise ValueError('slot.json records version %r, channel names %r' % (manifest.get('version'), channel['version']))
    if '_delta_refusal' in channel:
        raise ValueError('signed delta offer is malformed')
    extras = tool.validate_delta_files(channel['delta'], out, manifest['files']['root.img']) if channel.get('delta') else []
    if names != sorted([chan[0], chan[0] + '.sig', 'slot.json', *extras]):
        raise ValueError('channel directory must contain exactly its signed files (missing or unlisted delta assets)')
    kind = channel_for(channel['version'])
    if chan[0] != 'image-%s.json' % kind or channel.get('channel') != kind:
        raise ValueError('a release version goes in image-stable.json (channel stable), a prerelease in '
                         'image-beta.json (channel beta)')
    return chan[0]


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ['--check-dir']:
        try:
            if len(argv) != 3:
                raise ValueError('usage: --check-dir OUT WORK')
            print(check_dir(argv[1], argv[2], SIGNERS,
                            json.loads((Path(argv[2]) / 'candidate-descriptor.json').read_text())['archive']['sha256']))
        except Exception as error:   # OSError, ValueError, KeyError, the device's UpdateError
            print('prepare-os-release: refused: %s' % error, file=sys.stderr)
            return 1
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('work', type=Path)
    ap.add_argument('--version', required=True)
    ap.add_argument('--key', required=True, type=Path)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--notes', type=Path)
    group.add_argument('--changelog', type=Path)
    ap.add_argument('--signers', type=Path, default=SIGNERS)
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--delta-dir', type=Path, action='append', default=[])
    a = ap.parse_args(argv)
    try:
        result = prepare(a.work, a.version, a.key, a.out, a.notes, a.changelog, a.signers, a.delta_dir)
    except (OSError, ValueError, KeyError) as error:
        print('prepare-os-release: refused: %s' % error, file=sys.stderr)
        return 1
    except Exception as error:   # the device modules' UpdateError
        if type(error).__name__ != 'UpdateError':
            raise
        print('prepare-os-release: refused: %s' % error, file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
