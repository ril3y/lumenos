"""Every piece of state the image keeps under /var/lib must survive an A/B OS update, or be deliberately per slot.

/var is per slot (deleted with the slot); only image/ab/initramfs/init.c PERSIST carries over. A service that adds
a StateDirectory (or a literal /var/lib/<name> path) without classifying it here fails this test, instead of
silently losing owner keys, TLS identity or settings on the first OS update.
"""
from pathlib import Path
import importlib.util
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Deliberately per slot: they describe that slot's own software, so a new OS must start clean.
PER_SLOT = {
    'lumenos-graphics',   # GPU fallback marker: a new OS ships new drivers and must retry them
    'dpkg', 'apt', 'dbus',
    'lemonshatter',       # installer-side path referenced by host tools, not created on the Mirror
}


def persisted():
    text = (ROOT / 'image/ab/initramfs/init.c').read_text()
    body = text[text.index('PERSIST[] = {'):]
    body = body[:body.index('};')]
    return set(re.findall(r'"([^"]+)"', body))


def covered(name, persist):
    path = 'var/lib/' + name
    return any(path == p or path.startswith(p + '/') for p in persist)


def image_state_names():
    names = {}
    for base in ('services', 'rootfs/overlay', 'image', 'scripts'):
        for f in (ROOT / base).rglob('*'):
            if not f.is_file() or f.suffix in ('.md', '.pyc') or 'test' in f.name:
                continue
            try:
                text = f.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            for line in re.findall(r'^StateDirectory=(.*)$', text, re.M):
                for n in line.split():
                    names.setdefault(n.split('/')[0].split(':')[0], set()).add(str(f.relative_to(ROOT)))
            for n in re.findall(r'/var/lib/([A-Za-z0-9_.-]+)', text):
                names.setdefault(n, set()).add(str(f.relative_to(ROOT)))
    return names


class Persistence(unittest.TestCase):
    def test_every_state_directory_is_persisted_or_per_slot(self):
        persist = persisted()
        missing = {n: sorted(src)[:3] for n, src in image_state_names().items()
                   if n not in PER_SLOT and not covered(n, persist)}
        self.assertEqual(missing, {}, 'classify these in init.c PERSIST or PER_SLOT')

    def test_owner_state_is_carried_over(self):
        persist = persisted()
        for name in ('lumenos-control', 'lumenos-control-tls', 'lumenos-service-control', 'lumenos-update',
                     'mirror-firstboot', 'lumenos'):
            self.assertTrue(covered(name, persist), name)
        self.assertFalse(covered('lumenos-graphics', persist))

    def test_prepare_userdata_agrees_with_the_initramfs(self):
        spec = importlib.util.spec_from_file_location('prep', ROOT / 'image/ab/prepare-userdata.py')
        prep = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prep)
        prep.check_init_matches_persist()
        self.assertEqual(set(prep.PERSIST), persisted())


if __name__ == '__main__':
    unittest.main()
