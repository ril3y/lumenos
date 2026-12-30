#!/usr/bin/python3
"""One owner SSH-key request from the web server's own UID. Runs as `mirror`, without privilege."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import signal
import socket
import struct
import sys
import time

spec = importlib.util.spec_from_file_location('ssh_native', Path(__file__).with_name('ssh_policy.py'))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

MAX_REQUEST = P.MAX_LINE + 1024
FIELDS = {'status': {'op'}, 'add': {'op', 'key'}, 'remove': {'op', 'fingerprint', 'confirm_last'}}


def decode(raw):
    P.require(raw.endswith(b'\n') and raw.count(b'\n') == 1, 'ssh_fields_invalid')
    try:
        value = json.loads(raw)
    except ValueError:
        raise P.SshError('ssh_fields_invalid') from None
    P.require(type(value) is dict and type(value.get('op')) is str and value['op'] in FIELDS, 'ssh_fields_invalid')
    P.require(set(value) == FIELDS[value['op']], 'ssh_fields_invalid')
    return value


def handle(value, store):
    op = value['op']
    if op == 'status':
        return store.status()
    if op == 'add':
        P.require(type(value['key']) is str, 'ssh_fields_invalid')
        return store.add(value['key'])
    return store.remove(value['fingerprint'], confirm_last=value['confirm_last'])


def main():
    signal.alarm(25)
    conn = socket.socket(fileno=os.dup(0))
    deadline = time.monotonic() + 5
    raw = b''
    try:
        uid = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        P.require(uid == pwd.getpwnam('lumenos-control').pw_uid, 'ssh_peer_refused')
        while b'\n' not in raw and len(raw) <= MAX_REQUEST:
            left = deadline - time.monotonic()
            P.require(left > 0, 'ssh_unavailable')
            conn.settimeout(left)
            chunk = conn.recv(MAX_REQUEST + 1 - len(raw))
            if not chunk:
                break
            raw += chunk
        value = decode(raw)
        result = handle(value, P.Store(Path(pwd.getpwuid(os.getuid()).pw_dir)))
        if value['op'] != 'status':
            # The journal keeps who-changed-what without the key material.
            print('ssh %s %s' % (value['op'], result['changed']['fingerprint']), file=sys.stderr)
        reply = {'ok': True, 'ssh': result}
    except (P.SshError, OSError, KeyError, TimeoutError):
        error = sys.exc_info()[1]
        reply = {'ok': False, 'error': str(error) if isinstance(error, P.SshError) else 'ssh_unavailable'}
    try:
        conn.settimeout(2)
        conn.sendall((json.dumps(reply, separators=(',', ':')) + '\n').encode())
    finally:
        conn.close()


if __name__ == '__main__':
    main()
