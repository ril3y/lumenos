#!/usr/bin/env python3
"""Release notes for LumenOS channel files (UI and OS), checked with the device's own rules.

    release-notes.py from-changelog CHANGELOG.md --version 1.2.0 [--title TEXT] [--out notes.json]
    release-notes.py add CHANNEL.json --notes notes.json

from-changelog: take the `## <version>` section of a Markdown changelog and write the
notes object {"title": str, "items": [str]}. The heading may be `## 1.2.0`, `## v1.2.0`,
`## [1.2.0] - 2026-12-24` or `## 1.2.0 - Short title`; text after the version (other than a
date) becomes the title, else --title, else "LumenOS <version>". Each top-level `- ` or `* `
bullet in the section, sub-headings such as `### Fixed` included, becomes one item
(continuation lines are joined). Text is kept as written: the device
shows plain text and never interprets markup.

add: put validated notes into an UNSIGNED channel file before it is signed (the notes are then
covered by the signature like every other field). Refuses a channel that already has a .sig.

Validation is the updater's own (services/lumenos-update/lumenos-update: release_notes), so a
file this accepts is a file a Mirror accepts. Never reads or writes a signing key.
"""
import argparse
import importlib.machinery
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UPDATER = REPO / 'services/lumenos-update/lumenos-update'
DATE = re.compile(r'^\(?\d{4}-\d{2}-\d{2}\)?$')


def updater():
    loader = importlib.machinery.SourceFileLoader('lumenos_update_release', str(UPDATER))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


U = updater()


def heading_title(rest):
    """Title text after the version in a heading, without separators or a date."""
    parts = [p.strip() for p in re.split(r'\s+[-–—:]\s+|^[-–—:]\s+', rest) if p.strip()]
    parts = [re.sub(r'\s*\(\d{4}-\d{2}-\d{2}\)$', '', p) for p in parts if not DATE.fullmatch(p)]
    return ' - '.join(parts) or None


def from_changelog(text, version, title=None):
    U.parse_version(version)
    pattern = re.compile(r'^##\s+\[?v?%s\]?(?=\s|$)(.*)$' % re.escape(version))
    lines = text.splitlines()
    for start, line in enumerate(lines):
        match = pattern.match(line)
        if match:
            break
    else:
        raise U.UpdateError('no "## %s" section in the changelog' % version)
    items, current = [], None
    for line in lines[start + 1:]:
        if re.match(r'^#{1,2}\s', line):
            break
        bullet = re.match(r'^[-*]\s+(.*)$', line)
        if bullet:
            current = bullet.group(1).strip()
            items.append(current)
        elif current is not None and line.strip() and line[:1].isspace() and not re.match(r'^\s+[-*]\s', line):
            items[-1] = current = current + ' ' + line.strip()
        elif not line.strip():
            current = None
    notes = {'title': title or heading_title(match.group(1)) or 'LumenOS %s' % version, 'items': items}
    return U.release_notes(notes)


def load_notes(path):
    return U.release_notes(U.strict_json(Path(path).read_bytes(), 'notes file'))


def add_to_channel(channel_path, notes):
    channel_path = Path(channel_path)
    if Path(str(channel_path) + '.sig').exists():
        raise U.UpdateError('%s is already signed; add notes before signing' % channel_path.name)
    channel = U.strict_json(channel_path.read_bytes(), 'channel')
    if not isinstance(channel, dict) or channel.get('schema') != 1:
        raise U.UpdateError('not a schema-1 channel file')
    channel['notes'] = U.release_notes(notes)
    channel_path.write_text(json.dumps(channel, indent=1, sort_keys=True) + '\n')
    return channel


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='command', required=True)
    a = sub.add_parser('from-changelog')
    a.add_argument('changelog', type=Path)
    a.add_argument('--version', required=True)
    a.add_argument('--title')
    a.add_argument('--out', type=Path)
    b = sub.add_parser('add')
    b.add_argument('channel', type=Path)
    b.add_argument('--notes', required=True, type=Path)
    args = ap.parse_args(argv)
    try:
        if args.command == 'from-changelog':
            notes = from_changelog(args.changelog.read_text(), args.version, args.title)
            text = json.dumps(notes, indent=1, sort_keys=True) + '\n'
            if args.out:
                args.out.write_text(text)
            else:
                sys.stdout.write(text)
        else:
            add_to_channel(args.channel, load_notes(args.notes))
            print(args.channel)
    except (U.UpdateError, OSError) as exc:
        print('release-notes: %s' % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
