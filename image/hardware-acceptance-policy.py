"""Offline package/command contract; does not run target programs or hardware."""
from pathlib import Path

REQUIRED = Path(__file__).with_name('required-hardware-acceptance-packages.txt')
COMMANDS = ('python3', 'sudo', 'timeout', 'findmnt', 'ethtool', 'iw', 'ip',
            'hciconfig', 'hcitool', 'aplay', 'arecord', 'speaker-test', 'modetest',
            'gst-inspect-1.0', 'gst-launch-1.0', 'media-ctl', 'v4l2-ctl',
            'systemctl', 'journalctl', 'timedatectl', 'runuser')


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
