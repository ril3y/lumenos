"""Offline package/command contract; does not run target programs or hardware."""
from pathlib import Path
import hashlib
import json

REQUIRED = Path(__file__).with_name('required-hardware-acceptance-packages.txt')
COMMANDS = ('python3', 'sudo', 'timeout', 'findmnt', 'ethtool', 'iw', 'ip',
            'hciconfig', 'hcitool', 'aplay', 'arecord', 'speaker-test', 'modetest',
            'gst-inspect-1.0', 'gst-launch-1.0', 'media-ctl', 'v4l2-ctl',
            'systemctl', 'journalctl', 'timedatectl', 'runuser', 'eglinfo', 'evtest')

REPO = Path(__file__).resolve().parents[1]
CORPUS = 'usr/share/lumenos/acceptance/fixtures/'
FIXTURE_NAMES = ('manifest.json', 'LICENSE.txt', 'vpu-g1-8.h264', 'vpu-g2-8.hevc', 'gc520-portrait-8.h264')


def fixture_source_files():
    return ['image/generate-hardware-fixtures.py',
            *['rootfs/overlay/' + CORPUS + name for name in FIXTURE_NAMES]]


def fixture_records():
    directory = REPO / 'rootfs/overlay' / CORPUS
    manifest = json.loads((directory / 'manifest.json').read_text())
    if manifest.get('schema') != 1 or manifest.get('license') != 'CC0-1.0' or set(manifest.get('fixtures', {})) != {'h264', 'hevc', 'gc520'}:
        raise ValueError('hardware acceptance corpus identity')
    result = []
    for name in FIXTURE_NAMES:
        data = (directory / name).read_bytes()
        result.append({'path': CORPUS + name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    for row in manifest['fixtures'].values():
        if {'path': row['path'].lstrip('/'), 'bytes': row['bytes'], 'sha256': row['sha256']} not in result:
            raise ValueError('hardware acceptance source corpus pin mismatch')
    return result


def validate_fixture_records(records):
    if not isinstance(records, list):
        raise ValueError('hardware acceptance fixture producer records missing')
    for expected in fixture_records():
        if any(not isinstance(row, dict) for row in records):
            raise ValueError('hardware acceptance fixture producer record shape')
        found = [row for row in records if row.get('path') == expected['path']]
        if len(found) != 1 or any(found[0].get(k) != v for k, v in expected.items()):
            raise ValueError('hardware acceptance fixture producer record differs from source')


def required_packages():
    return {line.partition('#')[0].strip() for line in REQUIRED.read_text().splitlines()
            if line.partition('#')[0].strip()}


def validate_packages(manifest):
    if manifest.get('schema_version') != 1 or manifest.get('target_architecture') != 'arm64':
        raise ValueError('hardware acceptance package identity/architecture missing')
    rows = manifest.get('packages')
    if not isinstance(rows, list):
        raise ValueError('hardware acceptance package records missing')
    found = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'package', 'version', 'architecture'}:
            raise ValueError('hardware acceptance package record shape')
        name, version = row['package'], row['version']
        if (not isinstance(name, str) or name in found or row['architecture'] not in ('arm64', 'all')
                or not isinstance(version, str) or not version or len(version) > 128
                or any(c.isspace() or not c.isprintable() for c in version)):
            raise ValueError('hardware acceptance package duplicate/version/architecture')
        found.add(name)
    if found != required_packages():
        raise ValueError('hardware acceptance package set differs from required diagnostics')
