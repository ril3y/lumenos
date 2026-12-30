"""Bounded root-peer camera IPC. No descriptors or paths cross this protocol."""
import json
import math
import socket
import struct
import time

HEADER_MAX = 4096
READ_MAX = 64 * 1024
JPEG_MAX = 512 * 1024
FRAME_MAX = 520 * 1024
BUDGET = 0.5


class ProtocolError(ValueError):
    pass


def strict(raw):
    def pairs(rows):
        value = {}
        for key, item in rows:
            if key in value:
                raise ProtocolError('duplicate_key')
            value[key] = item
        return value
    def constant(_):
        raise ProtocolError('non_finite')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ProtocolError('bad_json') from exc
    if type(value) is not dict:
        raise ProtocolError('header_not_object')
    return value


def encode(header, payload=b''):
    if type(header) is not dict or 'payload_bytes' in header or type(payload) is not bytes:
        raise ProtocolError('invalid_frame')
    raw = json.dumps({**header, 'payload_bytes': len(payload)}, separators=(',', ':'),
                     allow_nan=False).encode()
    if not 0 < len(raw) <= HEADER_MAX or len(payload) > JPEG_MAX or 4 + len(raw) + len(payload) > FRAME_MAX:
        raise ProtocolError('frame_too_large')
    return struct.pack('!I', len(raw)) + raw + payload


def length(header):
    value = header.get('payload_bytes')
    if type(value) is not int or not 0 <= value <= JPEG_MAX:
        raise ProtocolError('payload_size')
    return value


def recv(sock, *, budget=BUDGET, monotonic=time.monotonic):
    """One absolute budget covers prefix, header and payload; no timeout reset per byte."""
    end = monotonic() + budget
    def take(count):
        result = bytearray()
        while len(result) < count:
            left = end - monotonic()
            if left <= 0:
                raise ProtocolError('frame_timeout')
            sock.settimeout(left)
            try:
                data = sock.recv(count - len(result))
            except OSError as exc:
                raise ProtocolError('frame_io') from exc
            if not data:
                raise ProtocolError('short_frame')
            result.extend(data)
        return bytes(result)
    size, = struct.unpack('!I', take(4))
    if not 0 < size <= HEADER_MAX:
        raise ProtocolError('header_size')
    header = strict(take(size))
    amount = length(header)
    if 4 + size + amount > FRAME_MAX:
        raise ProtocolError('frame_too_large')
    return header, take(amount)


def send(sock, header, payload=b'', *, budget=BUDGET, monotonic=time.monotonic):
    data = memoryview(encode(header, payload))
    end = monotonic() + budget
    while data:
        left = end - monotonic()
        if left <= 0:
            raise ProtocolError('frame_timeout')
        sock.settimeout(left)
        try:
            count = sock.send(data)
        except OSError as exc:
            raise ProtocolError('frame_io') from exc
        if count <= 0:
            raise ProtocolError('short_write')
        data = data[count:]


class Decoder:
    """Nonblocking worker pipe decoder; partial frames expire independently of reads."""
    def __init__(self, monotonic=time.monotonic):
        self.buffer = bytearray()
        self.monotonic = monotonic
        self.started = None

    def feed(self, raw):
        if raw and self.started is None:
            self.started = self.monotonic()
        if len(self.buffer) + len(raw) > FRAME_MAX:
            raise ProtocolError('buffer_full')
        self.buffer.extend(raw)

    def pop(self):
        if self.started is not None and self.monotonic() - self.started > BUDGET:
            raise ProtocolError('frame_timeout')
        if len(self.buffer) < 4:
            return None
        size, = struct.unpack('!I', self.buffer[:4])
        if not 0 < size <= HEADER_MAX:
            raise ProtocolError('header_size')
        if len(self.buffer) < 4 + size:
            return None
        header = strict(self.buffer[4:4 + size])
        total = 4 + size + length(header)
        if total > FRAME_MAX:
            raise ProtocolError('frame_too_large')
        if len(self.buffer) < total:
            return None
        payload = bytes(self.buffer[4 + size:total])
        del self.buffer[:total]
        self.started = self.monotonic() if self.buffer else None
        return header, payload


def root_peer(sock):
    _, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return uid == 0
