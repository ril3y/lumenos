#!/usr/bin/python3
"""Socket-activated camera broker. Installed modules are in the immutable image directory."""
import os
from pathlib import Path
import signal
import re
import socket
import stat
import sys
import threading
import time

# -I excludes cwd/user imports; this single explicit directory is the verified installed image payload.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import broker
import storage
import wire
import qualification

SOCKET = '/run/lumenos-camera-broker'
STATE = Path('/var/lib/lumenos-camera')
QUALIFICATION = Path('/usr/share/lumenos/camera-broker/qualification.json')


def running_source():
    """Only the booted, root-owned slot manifest selects the image source; no caller path."""
    try:
        raw = Path('/proc/cmdline').read_bytes()
        if len(raw) > 4096:
            return None
        slots = [v.split('=', 1)[1] for v in raw.decode('ascii').split() if v.startswith('lumenos.slot=')]
        if len(slots) != 1 or slots[0] not in ('a', 'b'):
            return None
        path = '/lumenos/userdata/slots/' + slots[0] + '/slot.json'
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if not (stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                    and not info.st_mode & 0o022 and 0 < info.st_size <= 65536):
                return None
            body = os.read(fd, 65537)
        finally:
            os.close(fd)
        manifest = wire.strict(body)
        value = manifest.get('source_commit')
        if (manifest.get('schema') != 1 or manifest.get('layout') != 'ab-1'
                or type(value) is not str or not re.fullmatch(r'[0-9a-f]{40}', value)):
            return None
        return value
    except (OSError, ValueError, UnicodeError):
        return None


def cgroup_members():
    rows = Path('/proc/self/cgroup').read_text().splitlines()
    if len(rows) != 1 or not rows[0].startswith('0::/'):
        raise broker.CameraError('camera_uncertain')
    relative = rows[0][3:]
    if '..' in Path(relative).parts:
        raise broker.CameraError('camera_uncertain')
    path = Path('/sys/fs/cgroup') / relative.lstrip('/') / 'cgroup.procs'
    with path.open('rb') as inp:
        raw = inp.read(8193)
    if len(raw) > 8192:
        raise broker.CameraError('camera_uncertain')
    try:
        result = {int(v) for v in raw.split()}
    except ValueError:
        raise broker.CameraError('camera_uncertain') from None
    if not result or any(v <= 0 for v in result):
        raise broker.CameraError('camera_uncertain')
    return result


def listener():
    if os.environ.get('LISTEN_PID') != str(os.getpid()) or os.environ.get('LISTEN_FDS') != '1':
        raise broker.CameraError('camera_socket_unavailable')
    sock = socket.socket(fileno=3)
    sock.set_inheritable(False)
    info = os.stat(SOCKET, follow_symlinks=False)
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600
            or sock.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM
            or not sock.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) or sock.getsockname() != SOCKET):
        sock.close()
        raise broker.CameraError('camera_socket_unavailable')
    return sock


class Uncertain:
    def __init__(self, reason):
        import secrets
        self.instance, self.reason = secrets.token_hex(16), reason

    def tick(self):
        pass

    def handle(self, request, payload=b''):
        if request == {'op': 'status'} and not payload:
            return {'broker_instance': self.instance, 'qualified': False, 'state': 'uncertain', 'error': self.reason}, b''
        raise broker.CameraError(self.reason)


def serve(sock, engine, stopped):
    capacity = threading.BoundedSemaphore(4)
    def client(conn):
        try:
            if not wire.root_peer(conn):
                return
            header, payload = wire.recv(conn)
            header.pop('payload_bytes')
            try:
                result, output = engine.handle(header, payload)
                wire.send(conn, {'ok': True, 'result': result}, output)
            except (broker.CameraError, storage.StorageError, OSError, ValueError) as exc:
                code = str(exc)
                if not code or len(code) > 80 or any(c not in 'abcdefghijklmnopqrstuvwxyz_0123456789' for c in code):
                    code = 'camera_unavailable'
                wire.send(conn, {'ok': False, 'error': code})
        except (wire.ProtocolError, OSError):
            pass  # malformed frames close only the connection, never its session
        finally:
            conn.close()
            capacity.release()
    def watchdog():
        while not stopped.wait(0.05):
            try:
                engine.tick()
            except BaseException:
                # A failed watchdog is not permission to keep a sensor lease running.
                stopped.set()
                return
    thread = threading.Thread(target=watchdog, daemon=True)
    thread.start()
    sock.settimeout(0.1)
    while not stopped.is_set():
        try:
            conn, _ = sock.accept()
        except socket.timeout:
            continue
        if not capacity.acquire(blocking=False):
            conn.close()
            continue
        threading.Thread(target=client, args=(conn,), daemon=True).start()


def main():
    sock = listener()
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    catalog = None
    try:
        # The check precedes partial reconciliation or opening a writable catalog.
        if cgroup_members() != {os.getpid()}:
            raise broker.CameraError('camera_uncertain')
        catalog = storage.Catalog(STATE.resolve(strict=True))
        catalog.reconcile(True)
        qualified = qualification.qualified(QUALIFICATION, Path(__file__).resolve().parent, '/etc/systemd/system',
                                             source_commit=running_source())
        engine = broker.Broker(catalog, boot, qualified=qualified, cgroup_members=cgroup_members)
    except (broker.CameraError, storage.StorageError, OSError) as exc:
        engine = Uncertain('camera_uncertain')
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    try:
        serve(sock, engine, stopped)
    finally:
        try:
            if isinstance(engine, broker.Broker):
                with engine.lock:
                    if engine.live:
                        engine._fence(engine.live, 'broker_stopped')
                deadline = time.monotonic() + 3
                while engine.live and time.monotonic() < deadline:
                    try:
                        engine.tick()
                    except BaseException:
                        break
                    time.sleep(0.02)
                if engine.live and engine.live['worker']:
                    engine.live['worker'].signal(signal.SIGKILL)
                    # Unit KillMode=control-group is the final backstop; no retirement claim here.
                engine.close()
        finally:
            sock.close()
            if catalog is not None:
                catalog.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
