"""SSH login keys for the `mirror` account, managed from the owner page.

The helper that uses this runs AS `mirror` (lumenos-control-ssh@.service), so it can only change
that account's own ~/.ssh/authorized_keys and needs no privilege. The Mirror's host keys are read
from their public files only, so the owner can check the fingerprint SSH shows on first connect.

Keys are parsed strictly: one plain OpenSSH public key per line (no options), a known modern type,
a well-formed key blob, RSA of at least 3072 bits, and a short printable comment. Lines the page
does not manage (comments, keys with options, anything it cannot parse) are kept exactly as they
are and counted, never rewritten or removed.
"""
import base64
import binascii
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile


class SshError(Exception):
    """A refusal with a stable code, e.g. ssh_key_invalid."""


def require(condition, code):
    if not condition:
        raise SshError(code)


KEY_TYPES = {
    'ssh-ed25519': 'Ed25519',
    'sk-ssh-ed25519@openssh.com': 'Ed25519 security key',
    'ecdsa-sha2-nistp256': 'ECDSA P-256',
    'ecdsa-sha2-nistp384': 'ECDSA P-384',
    'ecdsa-sha2-nistp521': 'ECDSA P-521',
    'sk-ecdsa-sha2-nistp256@openssh.com': 'ECDSA security key',
    'ssh-rsa': 'RSA',
}
ECDSA_POINT = {'nistp256': (65, 256), 'nistp384': (97, 384), 'nistp521': (133, 521)}
RSA_MIN_BITS = 3072
MAX_KEYS = 32
MAX_LINE = 16 * 1024
MAX_FILE = 256 * 1024
MAX_APPLICATION = 256
COMMENT = re.compile(r'[\x21-\x7e](?:[\x20-\x7e]{0,126}[\x21-\x7e])?\Z')
FINGERPRINT = re.compile(r'SHA256:[A-Za-z0-9+/]{43}\Z')
HOST_KEYS = ('ed25519', 'ecdsa', 'rsa')
KEYS_FILE = 'authorized_keys'
LOCK_FILE = '.lumenos-ssh.lock'


def fingerprint(blob):
    """The fingerprint ssh and ssh-keygen print: SHA256:<unpadded base64 of sha256(blob)>."""
    return 'SHA256:' + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')


def _strings(blob):
    """The SSH wire strings of a key blob; every byte must belong to one."""
    parts, i = [], 0
    while i < len(blob):
        require(i + 4 <= len(blob), 'ssh_key_invalid')
        (n,) = struct.unpack('>I', blob[i:i + 4])
        i += 4
        require(n <= len(blob) - i, 'ssh_key_invalid')
        parts.append(blob[i:i + n])
        i += n
    return parts


def _mpint(value):
    """A positive SSH mpint: no sign bit, no needless leading zero."""
    require(value and not value[0] & 0x80, 'ssh_key_invalid')
    require(value[0] != 0 or (len(value) > 1 and value[1] & 0x80), 'ssh_key_invalid')
    return int.from_bytes(value, 'big')


def _bits(kind, blob, *, minimum):
    """Checks the blob's structure for `kind` and returns its size in bits."""
    parts = _strings(blob)
    require(parts and parts[0] == kind.encode(), 'ssh_key_invalid')
    if kind == 'ssh-ed25519':
        require(len(parts) == 2 and len(parts[1]) == 32, 'ssh_key_invalid')
        return 256
    if kind == 'sk-ssh-ed25519@openssh.com':
        require(len(parts) == 3 and len(parts[1]) == 32, 'ssh_key_invalid')
        require(0 < len(parts[2]) <= MAX_APPLICATION, 'ssh_key_invalid')
        return 256
    if kind.startswith('ecdsa-sha2-'):
        curve = kind[len('ecdsa-sha2-'):]
        size, bits = ECDSA_POINT[curve]
        require(len(parts) == 3 and parts[1] == curve.encode(), 'ssh_key_invalid')
        require(len(parts[2]) == size and parts[2][0] == 4, 'ssh_key_invalid')
        return bits
    if kind == 'sk-ecdsa-sha2-nistp256@openssh.com':
        require(len(parts) == 4 and parts[1] == b'nistp256', 'ssh_key_invalid')
        require(len(parts[2]) == 65 and parts[2][0] == 4, 'ssh_key_invalid')
        require(0 < len(parts[3]) <= MAX_APPLICATION, 'ssh_key_invalid')
        return 256
    # ssh-rsa
    require(len(parts) == 3, 'ssh_key_invalid')
    exponent, modulus = _mpint(parts[1]), _mpint(parts[2])
    require(exponent >= 3 and exponent & 1, 'ssh_key_invalid')
    bits = modulus.bit_length()
    require(not minimum or bits >= RSA_MIN_BITS, 'ssh_key_too_weak')
    return bits


def parse_key(line, *, minimum=True):
    """One public key line -> {kind, label, bits, fingerprint, comment, line}. Raises SshError.

    `minimum=False` skips the RSA size floor (used only for reading the Mirror's own host keys)."""
    require(isinstance(line, str) and len(line) <= MAX_LINE, 'ssh_key_invalid')
    line = line.strip()
    require(line and not any(c in line for c in '\r\n\x00'), 'ssh_key_invalid')
    fields = line.split(None, 2)
    kind = fields[0]
    if kind not in KEY_TYPES:
        # A known type later in the line means options came first (from=, command=, ...).
        options = any(word in KEY_TYPES for word in line.split())
        raise SshError('ssh_key_options_refused' if options else 'ssh_key_type_refused')
    require(len(fields) >= 2, 'ssh_key_invalid')
    try:
        blob = base64.b64decode(fields[1], validate=True)
    except (binascii.Error, ValueError):
        raise SshError('ssh_key_invalid') from None
    require(base64.b64encode(blob).decode() == fields[1], 'ssh_key_invalid')
    bits = _bits(kind, blob, minimum=minimum)
    comment = fields[2] if len(fields) == 3 else ''
    require(comment == '' or COMMENT.fullmatch(comment) is not None, 'ssh_key_comment_invalid')
    canonical = kind + ' ' + fields[1] + (' ' + comment if comment else '')
    return {'kind': kind, 'label': KEY_TYPES[kind], 'bits': bits, 'fingerprint': fingerprint(blob),
            'comment': comment, 'line': canonical}


def public_row(key):
    """The part of a parsed key the page shows (never the key material itself)."""
    return {k: key[k] for k in ('fingerprint', 'kind', 'label', 'bits', 'comment')}


def _keygen_fingerprint(keygen, line):
    """ssh-keygen's own reading of the key, so a key OpenSSH would not load is never written."""
    with tempfile.TemporaryDirectory() as scratch:
        path = os.path.join(scratch, 'key.pub')
        with open(path, 'w') as f:
            f.write(line + '\n')
        try:
            r = subprocess.run([keygen, '-l', '-E', 'sha256', '-f', path], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
                               env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})
        except (OSError, subprocess.TimeoutExpired):
            raise SshError('ssh_unavailable') from None
    words = r.stdout.decode('ascii', 'replace').split()
    require(r.returncode == 0 and len(words) >= 2, 'ssh_key_invalid')
    return words[1]


class Store:
    """The account's authorized_keys, opened without following links and owned by the account."""

    def __init__(self, home=Path('/home/mirror'), *, uid=None, etc_ssh=Path('/etc/ssh'),
                 keygen='/usr/bin/ssh-keygen', limit=MAX_KEYS):
        self.home = Path(home)
        self.uid = os.getuid() if uid is None else uid
        self.etc_ssh = Path(etc_ssh)
        self.keygen = keygen
        self.limit = limit

    # Files

    def _trusted(self, st, *, directory):
        kind_ok = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
        # sshd's StrictModes refuses group/world-writable paths; refuse them here too.
        require(kind_ok and st.st_uid == self.uid and not st.st_mode & 0o022, 'ssh_home_untrusted')
        require(directory or st.st_nlink == 1, 'ssh_home_untrusted')

    def _ssh_dir(self, *, create):
        """An fd for ~/.ssh, or None if it does not exist and `create` is False."""
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            home = os.open(self.home, flags)
        except OSError:
            raise SshError('ssh_home_untrusted') from None
        try:
            self._trusted(os.fstat(home), directory=True)
            try:
                fd = os.open('.ssh', flags, dir_fd=home)
            except FileNotFoundError:
                if not create:
                    return None
                os.mkdir('.ssh', 0o700, dir_fd=home)
                fd = os.open('.ssh', flags, dir_fd=home)
            except OSError:
                raise SshError('ssh_home_untrusted') from None
            try:
                self._trusted(os.fstat(fd), directory=True)
            except BaseException:
                os.close(fd)
                raise
            return fd
        finally:
            os.close(home)

    def _read(self, ssh):
        """The file's lines (without newlines); [] if it does not exist."""
        if ssh is None:
            return []
        try:
            fd = os.open(KEYS_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=ssh)
        except FileNotFoundError:
            return []
        except OSError:
            raise SshError('ssh_home_untrusted') from None
        try:
            st = os.fstat(fd)
            self._trusted(st, directory=False)
            require(st.st_size <= MAX_FILE, 'ssh_keys_unreadable')
            data = os.read(fd, MAX_FILE + 1)
            require(len(data) <= MAX_FILE, 'ssh_keys_unreadable')
        finally:
            os.close(fd)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            # Never rewrite a file we cannot read faithfully.
            raise SshError('ssh_keys_unreadable') from None
        lines = text.split('\n')
        if lines and lines[-1] == '':
            lines.pop()
        return lines

    def _write(self, ssh, lines):
        """Replaces the file atomically: temp file in ~/.ssh, fsync, rename, fsync the directory."""
        data = ''.join(line + '\n' for line in lines).encode('utf-8')
        # Never publish a file the next read would refuse: that would lock the page out of it.
        require(len(data) <= MAX_FILE, 'ssh_keys_full')
        name = '.%s.%d.tmp' % (KEYS_FILE, os.getpid())
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=ssh)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            os.unlink(name, dir_fd=ssh)
            raise
        os.close(fd)
        try:
            os.rename(name, KEYS_FILE, src_dir_fd=ssh, dst_dir_fd=ssh)
        except BaseException:
            os.unlink(name, dir_fd=ssh)
            raise
        os.fsync(ssh)

    def _locked(self, ssh):
        fd = os.open(LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=ssh)
        try:
            self._trusted(os.fstat(fd), directory=False)
            fcntl.flock(fd, fcntl.LOCK_EX)
        except BaseException:
            os.close(fd)
            raise
        return fd

    # Reading

    @staticmethod
    def _entries(lines):
        """(managed keys in file order, count of other lines). Blank lines are not counted."""
        keys, other, seen = [], 0, set()
        for line in lines:
            if not line.strip():
                continue
            try:
                key = parse_key(line, minimum=False)
            except SshError:
                other += 1
                continue
            if key['fingerprint'] not in seen:
                seen.add(key['fingerprint'])
                keys.append(key)
        return keys, other

    def host_keys(self):
        """The Mirror's own host keys, from their .pub files (missing or unreadable ones skipped)."""
        rows = []
        for name in HOST_KEYS:
            path = self.etc_ssh / ('ssh_host_%s_key.pub' % name)
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError:
                continue
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    continue
                text = os.read(fd, MAX_LINE + 1).decode('ascii', 'replace')
            finally:
                os.close(fd)
            try:
                key = parse_key(text.split('\n')[0], minimum=False)
            except SshError:
                continue
            rows.append({'kind': key['kind'], 'label': key['label'], 'fingerprint': key['fingerprint']})
        return rows

    def status(self):
        ssh = self._ssh_dir(create=False)
        try:
            keys, other = self._entries(self._read(ssh))
        finally:
            if ssh is not None:
                os.close(ssh)
        return {'account': 'mirror', 'keys': [public_row(k) for k in keys], 'other_lines': other,
                'limit': self.limit, 'host_keys': self.host_keys(), 'rsa_min_bits': RSA_MIN_BITS}

    # Changing

    def add(self, line):
        key = parse_key(line)
        require(_keygen_fingerprint(self.keygen, key['line']) == key['fingerprint'], 'ssh_key_invalid')
        ssh = self._ssh_dir(create=True)
        try:
            lock = self._locked(ssh)
            try:
                lines = self._read(ssh)
                keys, _ = self._entries(lines)
                require(all(k['fingerprint'] != key['fingerprint'] for k in keys), 'ssh_key_exists')
                require(len(keys) < self.limit, 'ssh_key_limit')
                self._write(ssh, lines + [key['line']])
            finally:
                os.close(lock)
        finally:
            os.close(ssh)
        return {**self.status(), 'changed': public_row(key)}

    def remove(self, fingerprint, *, confirm_last=False):
        require(isinstance(fingerprint, str) and FINGERPRINT.fullmatch(fingerprint), 'ssh_fields_invalid')
        require(type(confirm_last) is bool, 'ssh_fields_invalid')
        ssh = self._ssh_dir(create=False)
        require(ssh is not None, 'ssh_key_not_found')
        try:
            lock = self._locked(ssh)
            try:
                lines = self._read(ssh)
                keys, _ = self._entries(lines)
                found = [k for k in keys if k['fingerprint'] == fingerprint]
                require(found, 'ssh_key_not_found')
                # Removing the last key the page manages ends SSH login unless another method
                # (an unmanaged line) still works: the page asks the owner to confirm it.
                require(len(keys) > 1 or confirm_last, 'ssh_last_key')
                kept = []
                for line in lines:
                    try:
                        if parse_key(line, minimum=False)['fingerprint'] == fingerprint:
                            continue
                    except SshError:
                        pass
                    kept.append(line)
                self._write(ssh, kept)
            finally:
                os.close(lock)
        finally:
            os.close(ssh)
        return {**self.status(), 'changed': public_row(found[0])}
