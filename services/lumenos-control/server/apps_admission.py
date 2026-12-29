"""App media admission across a privilege boundary.

The Apps helper runs as uid 0 (no capabilities) and must never parse untrusted video or decode overlay
pixels itself. Those jobs run in lumenos-apps-admission@.service: socket-activated per connection,
DynamicUser, no supplementary groups, no network, memory/CPU/runtime limits. The helper reaches it through
/run/lumenos-apps-admission.sock (root-only, SEQPACKET).

Protocol, one request per connection:
  request   one packet: JSON {"op": "video", "max_seconds": n} or {"op": "overlay"}, carrying exactly one
            fd (SCM_RIGHTS): a memfd sealed against write, shrink and grow, holding the input bytes
  reply     one packet: JSON {"ok": true, "bytes": N, ...facts} or {"ok": false, "error": reason,
            "unqualified": bool}, then N bytes of derived output in packets of at most CHUNK bytes

  video     input: the package's MP4; facts {seconds, frames}; output: the derived Annex-B stream
            (apps_media.check_mp4, which admits every access unit's slice headers and SPS/PPS)
  overlay   input: the overlay PNG; output: premultiplied ARGB8888 (apps_media.decode_overlay)

LocalAdmission runs the same functions in-process. It is for publisher tools and tests only; the
helper uses SocketAdmission.
"""
import array
import json
import math
import os
import re
import socket
import sys
import time

import importlib.util
from pathlib import Path


def _shared(name, file):
    """Load a sibling module once under a fixed name so every importer shares its classes."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


M = _shared('lumenos_apps_media', 'apps_media.py')

SOCKET = '/run/lumenos-apps-admission.sock'
CHUNK = 64 * 1024
HEADER_MAX = 1024
TIMEOUT_S = 120
MAX_SECONDS = 60  # the largest max_seconds a request may carry
REASON = re.compile(r'[a-z0-9_]{1,80}')
SEALS = 0x0001 | 0x0002 | 0x0004 | 0x0008  # F_SEAL_SEAL | SHRINK | GROW | WRITE
LIMITS = {'video': (M.VIDEO_MAX, M.STREAM_MAX), 'overlay': (M.OVERLAY_MAX, M.WIDTH * M.HEIGHT * 4)}
F_ADD_SEALS, F_GET_SEALS = 1033, 1034


class AdmissionUnavailable(Exception):
    """The worker could not be reached or broke protocol: not a verdict on the media."""


def run(op, data, max_seconds=None):
    """The admission itself: (facts, output bytes). Raises apps_media.MediaError / Unqualified."""
    if op == 'video':
        seconds, frames, stream = M.check_mp4(data, max_seconds)
        return {'seconds': seconds, 'frames': frames}, stream
    if op == 'overlay':
        return {}, M.decode_overlay(data)
    raise M.MediaError('admission_op')


class LocalAdmission:
    """In-process admission (tools and tests only)."""

    def video(self, data, max_seconds):
        facts, stream = run('video', data, max_seconds)
        return facts['seconds'], facts['frames'], stream

    def overlay(self, data):
        return run('overlay', data)[1]


# ---------------------------------------------------------------- client (in the helper)

def sealed_memfd(data, name='lumenos-admission'):
    fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        view, done = memoryview(data), 0
        while done < len(data):
            done += os.write(fd, view[done:])
        import fcntl
        fcntl.fcntl(fd, F_ADD_SEALS, SEALS)
        return fd
    except BaseException:
        os.close(fd)
        raise


class SocketAdmission:
    """Admission through the sandboxed worker service."""

    def __init__(self, path=SOCKET, connect=None, timeout=TIMEOUT_S):
        self.path, self.timeout = path, timeout
        self.connect = connect or self._connect

    def _connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_CLOEXEC)
        try:
            sock.settimeout(self.timeout)
            sock.connect(self.path)
        except OSError:
            sock.close()
            raise AdmissionUnavailable('admission_unavailable') from None
        return sock

    def request(self, op, data, **args):
        need_in, need_out = LIMITS[op]
        if not isinstance(data, bytes) or len(data) > need_in:
            raise M.MediaError('%s_size_bytes' % op)
        deadline = time.monotonic() + self.timeout  # one deadline for the whole exchange
        fd = sealed_memfd(data)
        try:
            sock = self.connect()
        except BaseException:
            os.close(fd)
            raise
        with sock:
            try:
                header = json.dumps({'op': op, **args}, separators=(',', ':')).encode()
                sock.settimeout(_remaining(deadline))
                sock.sendmsg([header], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', [fd]))])
                os.close(fd)
                fd = -1
                reply = json.loads(_packet(sock, HEADER_MAX, deadline))
                _check_reply(op, reply, need_out)
                if not reply['ok']:
                    raise (M.Unqualified if reply['unqualified'] else M.MediaError)(reply['error'])
                out = bytearray()
                while len(out) < reply['bytes']:
                    out += _packet(sock, min(CHUNK, reply['bytes'] - len(out)), deadline)
                return reply, bytes(out)
            except M.MediaError:
                raise
            except (OSError, ValueError, UnicodeDecodeError):
                raise AdmissionUnavailable('admission_unavailable') from None
            finally:
                if fd >= 0:
                    os.close(fd)

    def video(self, data, max_seconds):
        reply, stream = self.request('video', data, max_seconds=max_seconds)
        if reply['seconds'] > max_seconds + 1e-9:
            raise AdmissionUnavailable('admission_unavailable')
        return reply['seconds'], reply['frames'], stream

    def overlay(self, data):
        return self.request('overlay', data)[1]


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise socket.timeout('admission deadline')
    return left


def _packet(sock, limit, deadline):
    """One whole SEQPACKET message of at most `limit` bytes: a longer (truncated) message, any ancillary
    data or an empty read (peer gone) is a protocol break. Descriptors that arrive anyway are closed."""
    sock.settimeout(_remaining(deadline))
    data, anc, flags, _ = sock.recvmsg(limit, socket.CMSG_SPACE(16 * 4))
    stray = array.array('i')
    for level, kind, payload in anc:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            stray.frombytes(payload[:len(payload) - len(payload) % stray.itemsize])
    for fd in stray:
        os.close(fd)
    if anc or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or not data:
        raise ValueError('admission packet')
    return data


def _check_reply(op, reply, need_out):
    """Exact reply schema per op; video facts must agree with each other and the request."""
    if type(reply) is not dict or type(reply.get('ok')) is not bool:
        raise ValueError('admission reply')
    if not reply['ok']:
        if set(reply) != {'ok', 'error', 'unqualified'} or type(reply['unqualified']) is not bool \
                or type(reply['error']) is not str or not REASON.fullmatch(reply['error']):
            raise ValueError('admission reply')
        return
    size = reply.get('bytes')
    if type(size) is not int or not 0 < size <= need_out:
        raise ValueError('admission reply')
    if op == 'overlay':
        if set(reply) != {'ok', 'bytes'} or size != need_out:
            raise ValueError('admission reply')
        return
    if set(reply) != {'ok', 'bytes', 'seconds', 'frames'}:
        raise ValueError('admission reply')
    seconds, frames = reply['seconds'], reply['frames']
    # Bound both to the protocol maximum (60 s) before any float conversion or division: JSON integers
    # are unbounded and 10**400 would overflow instead of being refused.
    if type(frames) is not int or not 0 < frames <= MAX_SECONDS * M.FPS:
        raise ValueError('admission reply')
    if type(seconds) not in (int, float) or not (0 < seconds <= MAX_SECONDS) or not math.isfinite(seconds) \
            or abs(seconds - frames / M.FPS) > 1e-9:
        raise ValueError('admission reply')


# ---------------------------------------------------------------- worker (in the sandboxed service)

def _read_input(fd, op):
    import fcntl
    import stat
    try:
        st = os.fstat(fd)
        seals = fcntl.fcntl(fd, F_GET_SEALS)  # EINVAL for anything but a sealable file (pipes, sockets)
    except OSError:
        raise M.MediaError('admission_input_not_sealed') from None
    if not stat.S_ISREG(st.st_mode) or seals & SEALS != SEALS:
        raise M.MediaError('admission_input_not_sealed')
    if st.st_size > LIMITS[op][0]:
        raise M.MediaError('%s_size_bytes' % op)
    out, at = bytearray(), 0
    while at < st.st_size:
        piece = os.pread(fd, min(CHUNK * 16, st.st_size - at), at)
        if not piece:
            raise M.MediaError('admission_input_truncated')
        out += piece
        at += len(piece)
    return bytes(out)


def serve(sock):
    """Answer one request on a connected SEQPACKET socket."""
    fds = array.array('i')
    msg, anc, flags, _ = sock.recvmsg(HEADER_MAX, socket.CMSG_SPACE(2 * fds.itemsize))
    for level, kind, data in anc:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            fds.frombytes(data[:len(data) - len(data) % fds.itemsize])
    try:
        try:
            if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or len(fds) != 1:
                raise M.MediaError('admission_request')
            request = json.loads(msg)
            op = request.get('op') if type(request) is dict else None
            if op == 'video':
                max_seconds = request.get('max_seconds')
                if set(request) != {'op', 'max_seconds'} or type(max_seconds) not in (int, float) or not 0 < max_seconds <= MAX_SECONDS:
                    raise M.MediaError('admission_request')
            elif op == 'overlay':
                max_seconds = None
                if set(request) != {'op'}:
                    raise M.MediaError('admission_request')
            else:
                raise M.MediaError('admission_request')
            facts, out = run(op, _read_input(fds[0], op), max_seconds)
            if len(out) > LIMITS[op][1]:
                raise M.MediaError('%s_output_size' % op)
        except M.MediaError as exc:
            # Reasons cross as [a-z0-9_] only (some embed a box fourcc, which is arbitrary bytes).
            reason = re.sub(r'[^a-z0-9_]', '_', str(exc).lower())[:80] or 'refused'
            sock.send(json.dumps({'ok': False, 'error': reason, 'unqualified': isinstance(exc, M.Unqualified)}).encode())
            return
        except ValueError:
            sock.send(json.dumps({'ok': False, 'error': 'admission_request', 'unqualified': False}).encode())
            return
        sock.send(json.dumps({'ok': True, 'bytes': len(out), **facts}).encode())
        view = memoryview(out)
        for at in range(0, len(out), CHUNK):
            sock.send(view[at:at + CHUNK])
    finally:
        for fd in fds:
            os.close(fd)


def main():
    # systemd Accept=yes hands the connected socket on stdin (StandardInput=socket).
    sock = socket.socket(fileno=0)
    if sock.family != socket.AF_UNIX or sock.type != socket.SOCK_SEQPACKET:
        sys.exit('lumenos-apps-admission: stdin is not the admission socket')
    try:
        sock.settimeout(TIMEOUT_S)
        serve(sock)
    finally:
        sock.close()


if __name__ == '__main__':
    main()
