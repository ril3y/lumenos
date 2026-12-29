#!/usr/bin/env python3
"""Build the signed LumenOS store index from built packages.

  python3 -I tools/apps/store-index.py --packages dist/ --publishers apps/publishers.json \
      --revision 3 --base-url https://github.com/ril3y/lumenos/releases/download \
      --out dist/index --sign-key ~/keys/lumenos-store

Writes OUT/index.json (canonical JSON: sorted keys, compact, trailing newline) and, with
--sign-key, OUT/index.json.sig (`ssh-keygen -Y sign -n lumenos-store`).

publishers.json (the input, kept in apps/):
  {"schema":1,"publishers":{"<publisher id>":{"key":"ssh-ed25519 AAAA...","apps":["boo"]}}}

Every package must verify against its publisher's key (namespace lumenos-app), its app id
must be one that publisher may ship, and no app id may appear twice. Pure stdlib.
"""
import argparse
import importlib.util
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('lmapp_build', HERE / 'lmapp-build.py')
lmapp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lmapp)

STORE = 'lumenos'
NAMESPACE = 'lumenos-store'
KEY_RE = re.compile(r'ssh-ed25519 [A-Za-z0-9+/]+={0,2}')
BASE_RE = re.compile(r'https://github\.com/ril3y/lumenos/releases/download')


def load_publishers(path):
    doc = lmapp.strict_json(Path(path).read_bytes(), str(path))
    if not isinstance(doc, dict) or doc.get('schema') != 1 or not isinstance(doc.get('publishers'), dict):
        raise lmapp.PackageError('publishers.json must be {"schema":1,"publishers":{...}}')
    out = {}
    for name, entry in doc['publishers'].items():
        if not isinstance(entry, dict) or not isinstance(entry.get('apps'), list):
            raise lmapp.PackageError('publisher %s: needs "key" and "apps"' % name)
        key = entry.get('key')
        if not isinstance(key, str):
            raise lmapp.PackageError('publisher %s has no key yet; add its ssh-ed25519 public key' % name)
        key = ' '.join(key.split()[:2])  # drop the comment
        if not KEY_RE.fullmatch(key):
            raise lmapp.PackageError('publisher %s: key must be "ssh-ed25519 AAAA..."' % name)
        out[name] = {'key': key, 'apps': set(entry['apps'])}
    return out


def entry_for(path, publishers, base_url):
    data = Path(path).read_bytes()
    members = lmapp.read_ustar(data)
    app = lmapp.strict_json(members.get('app.json', b''), '%s app.json' % path.name)
    pub = app.get('publisher', {}).get('id') if isinstance(app.get('publisher'), dict) else None
    if pub not in publishers:
        raise lmapp.PackageError('%s: publisher %r is not in publishers.json' % (path.name, pub))
    if app.get('id') not in publishers[pub]['apps']:
        raise lmapp.PackageError('%s: publisher %s may not ship app %r' % (path.name, pub, app.get('id')))
    with tempfile.TemporaryDirectory() as tmp:
        signers = Path(tmp) / 'allowed_signers'
        signers.write_text('%s namespaces="%s" %s\n' % (pub, lmapp.NAMESPACE, publishers[pub]['key']))
        checked = lmapp.verify(data, signers, pub)
    app_id, version = checked['id'], checked['version']
    if path.name != '%s-%s.lmapp' % (app_id, version):
        raise lmapp.PackageError('%s: file name must be %s-%s.lmapp' % (path.name, app_id, version))
    row = {
        'id': app_id, 'version': version, 'revision': app.get('revision'), 'publisher': pub,
        'url': '%s/app-%s-%s/%s-%s.lmapp' % (base_url, app_id, version, app_id, version),
        'bytes': checked['bytes'], 'sha256': checked['sha256'],
        'declaration_sha256': checked['declaration_sha256'],
        'title': app.get('name'), 'summary': app.get('description'),
        'capabilities': app.get('capabilities'), 'limits': app.get('limits'),
    }
    if app.get('exceptions'):
        row['exceptions'] = app['exceptions']   # the Mirror requires it to equal the manifest's
    return row


def build_index(packages_dir, publishers_path, revision, base_url):
    if not isinstance(revision, int) or revision < 1:
        raise lmapp.PackageError('revision must be a positive integer')
    base_url = base_url.rstrip('/')
    if not BASE_RE.fullmatch(base_url):
        raise lmapp.PackageError('base url must be https://github.com/ril3y/lumenos/releases/download')
    publishers = load_publishers(publishers_path)
    apps, seen = [], set()
    for path in sorted(Path(packages_dir).glob('*.lmapp')):
        entry = entry_for(path, publishers, base_url)
        if entry['id'] in seen:
            raise lmapp.PackageError('app %s appears twice' % entry['id'])
        seen.add(entry['id'])
        apps.append(entry)
    if not apps:
        raise lmapp.PackageError('no .lmapp files in %s' % packages_dir)
    used = {a['publisher'] for a in apps}
    return {'schema': 1, 'store': STORE, 'revision': revision,
            'publishers': {name: publishers[name]['key'] for name in sorted(used)},
            'apps': sorted(apps, key=lambda a: a['id'])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--packages', required=True, help='folder of <id>-<version>.lmapp files')
    parser.add_argument('--publishers', required=True, help='publishers.json')
    parser.add_argument('--revision', required=True, type=int, help='index revision, higher than the last one')
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--out', required=True, help='folder for index.json and index.json.sig')
    parser.add_argument('--sign-key', help='store private key; without it the index is left unsigned')
    args = parser.parse_args(argv)
    try:
        index = build_index(args.packages, args.publishers, args.revision, args.base_url)
        data = lmapp.canonical(index)
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / 'index.json').write_bytes(data)
        if args.sign_key:
            (out / 'index.json.sig').write_bytes(lmapp.ssh_sign(args.sign_key, data, NAMESPACE))
        print('index.json revision %d, %d app(s), sha256 %s%s' % (
            args.revision, len(index['apps']), lmapp.sha256(data), '' if args.sign_key else ' (UNSIGNED)'))
    except (lmapp.PackageError, OSError, lmapp.subprocess.CalledProcessError) as exc:
        print('refused: %s' % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
