"""Explicit synthetic-root dependency injection for updater tests (never product config)."""
import importlib.util
import os
from pathlib import Path
import sys

SOURCE = Path(__file__).resolve().parents[1] / 'services/lumenos-update'


def install_context(updater, root):
    modules = []
    for name in updater.DEVELOPER_LIBRARIES:
        key = '_updater_fixture_' + name
        if key not in sys.modules:
            spec = importlib.util.spec_from_file_location(key, SOURCE / (name + '.py'))
            module = importlib.util.module_from_spec(spec); sys.modules[key] = module
            spec.loader.exec_module(module)
        modules.append(sys.modules[key])
    P, S, T, R = modules[:4]
    def context(component, url, fetcher, signers):
        base = os.open(root, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try: store = S.Store(P, base=base, owner=os.geteuid())
        finally: os.close(base)
        try: return R.Context(P, store, T, component, url, Path(signers).read_bytes(), fetcher)
        except BaseException: store.close(); raise
    updater._developer_context = context
    # Synthetic devices have no relation to this host's running kernel. Each test
    # opts into explicit kernel facts when it exercises that inventory path.
    updater.running_components = lambda version: {'rootfs':version} if version else {}
    updater._image_developer_modules = lambda: tuple(modules)
    raw_reader = getattr(updater, '_fixture_raw_origin_reader', updater._recorded_origin)
    updater._fixture_raw_origin_reader = raw_reader
    def origin_reader(path, component):
        logical = Path('/') / Path(path).relative_to(root)
        base = os.open(root, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try: store = S.Store(P, base=base, owner=os.geteuid())
        finally: os.close(base)
        with store: return raw_reader(logical, component, store=store)
    updater._recorded_origin = origin_reader
    return P, S, T, R


def configure_developer(updater, root, component, url):
    """Real throwaway key/CA and protected policy, with caller-owned synthetic root."""
    import hashlib
    import subprocess
    P, S, T, R = install_context(updater, root)
    key = root / 'scoped-development-key'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
    pub = ' '.join(Path(str(key)+'.pub').read_text().split()[:2])
    pem = root / 'private-ca.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes', '-days', '1',
                    '-subj', '/CN=Updater synthetic CA', '-addext', 'basicConstraints=critical,CA:TRUE',
                    '-keyout', str(root/'private-ca.key'), '-out', str(pem)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    endpoint = {'url': url, 'key': pub,
                'ca': {'pem': pem.read_text(), 'sha256': hashlib.sha256(
                    P.ssl.PEM_cert_to_DER_cert(pem.read_text())).hexdigest()}}
    for name in ('etc', 'var', 'var/lib'):
        (root/name).mkdir(mode=0o700)
    base = os.open(root, os.O_PATH | os.O_DIRECTORY)
    try: store = S.Store(P, base=base, owner=os.geteuid())
    finally: os.close(base)
    store.save({'enabled': True, 'components': {name: endpoint if name==component else None
                                             for name in ('ui', 'os')}}, 0)
    return P, S, T, R, store, key, endpoint
