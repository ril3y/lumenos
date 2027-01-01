"""QEMU-only client. Use the installed dispatch function and the real Accept=yes socket."""
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import stat

CONFIG = Path('/etc/lumenos/control.json')
PREVIOUS = CONFIG.with_suffix('.json.previous')
UNIT = Path('/etc/systemd/system/lumenos-control-networks.socket')
HOME, VPN, EXTRA = '192.168.6.0/24', '192.168.3.0/24', '10.5.4.3/32'


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def read(path):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
            and stat.S_IMODE(st.st_mode) == 0o644, 'unsafe ' + path.name)
    return path.read_bytes()


async def exercise(dispatch, original):
    raw = read(CONFIG)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    require(digest(raw) == original and not os.path.lexists(PREVIOUS), 'unexpected seed configuration')
    before = json.loads(raw)
    require(before['networks'] == [HOME, VPN], 'wrong network fixture')

    async def change(op, network, revision, expected=None):
        try:
            await dispatch(dict(peer='192.168.3.2', op=op, network=network, revision=revision))
        except ValueError as exc:
            if expected is None or str(exc) != expected:
                raise
        else:
            require(expected is None, 'unexpected success for ' + network)

    await change('remove', VPN, original, 'networks_current')
    await change('remove', HOME, original, 'networks_home')
    require(read(CONFIG) == raw and not os.path.lexists(PREVIOUS), 'refusal changed configuration')
    await change('add', EXTRA, original)
    added = read(CONFIG)
    require(json.loads(added) == dict(before, networks=[HOME, VPN, EXTRA])
            and read(PREVIOUS) == raw, 'incorrect addition or backup')
    await change('remove', EXTRA, original, 'networks_stale')
    require(read(CONFIG) == added and read(PREVIOUS) == raw, 'stale edit changed configuration')
    await change('remove', EXTRA, digest(added))
    require(read(CONFIG) == raw and read(PREVIOUS) == added, 'restore or backup mismatch')
    return {'uid': os.getuid(), 'seed_sha256': original, 'added_sha256': digest(added),
            'restored_sha256': digest(read(CONFIG)), 'previous_sha256': digest(read(PREVIOUS))}


def main():
    require('lumenos.qemutest=trial' in Path('/proc/cmdline').read_text().split(), 'not a trial fixture')
    user = pwd.getpwnam('lumenos-control')
    require(0 < os.getuid() == os.geteuid() == user.pw_uid, 'wrong client identity')
    link = UNIT.parent / 'sockets.target.wants' / UNIT.name
    require(link.is_symlink() and link.resolve(strict=True) == UNIT, 'socket enablement missing')
    spec = importlib.util.spec_from_file_location('networks_routes', '/usr/local/lib/lumenos-control/networks_routes.py')
    routes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(routes)
    sock = Path(routes.SOCKET).lstat()
    require(stat.S_ISSOCK(sock.st_mode) and sock.st_uid == 0 and sock.st_gid == user.pw_gid
            and stat.S_IMODE(sock.st_mode) == 0o660, 'wrong socket identity')
    upgrade = json.loads(Path(__file__).with_name('fixture.json').read_bytes())['upgrade']
    print(json.dumps(asyncio.run(exercise(routes.dispatch, upgrade['networks_seed']))))


if __name__ == '__main__':
    main()
