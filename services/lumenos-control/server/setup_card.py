"""Public setup guidance, persisted separately from face/settings revisions.

No URL comes from an agent, browser or mutable control-info cache. The daemon supplies
its actual TLS origin, bind address and loaded-certificate fingerprint after admission.
"""
import fcntl
import ipaddress
import os
import re
import socket
import struct
from urllib.parse import urlsplit


def local_addresses():
    """Read local assignments without subprocesses, NETLINK, privilege or network I/O.

    SIOCGIFADDR covers primary IPv4 addresses (secondary-only assignments may safely
    suppress guidance). IPv6 comes from the kernel's bounded proc table. Any inability
    to inspect IPv4 is unavailable, never permission to advertise a cached address.
    """
    try:
        names = os.listdir('/sys/class/net')
        if len(names) > 512:
            return None
        result = set()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for name in names:
                encoded = name.encode('ascii')
                if len(encoded) > 15:
                    continue
                try:
                    raw = fcntl.ioctl(sock.fileno(), 0x8915, struct.pack('256s', encoded))
                except OSError as error:
                    # An interface without IPv4 is normal. Other errors fail closed.
                    import errno
                    if error.errno in (errno.EADDRNOTAVAIL, errno.ENODEV):
                        continue
                    raise
                result.add(socket.inet_ntoa(raw[20:24]))
        try:
            with open('/proc/net/if_inet6', 'rb') as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                return None
            for line in raw.splitlines():
                value = line.split()[0].decode('ascii')
                result.add(str(ipaddress.IPv6Address(int(value, 16))))
        except FileNotFoundError:
            pass  # IPv6 may be disabled in the kernel.
        return result
    except (OSError, ValueError, UnicodeError, IndexError):
        return None


class SetupCard:
    def __init__(self, control, *, need):
        self.control = control
        self.need = need
        self.db = control.tokens.db
        self.origin = self.bind = self.fingerprint = None
        self.listening = False
        self.addresses = local_addresses
        with self.db:
            self.db.execute('''CREATE TABLE IF NOT EXISTS setup_card(
                id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
                signed_in INTEGER NOT NULL CHECK(signed_in IN (0,1)),
                show INTEGER NOT NULL CHECK(show IN (0,1)))''')
            # Existing successful owner logins are the only migration evidence; agent
            # calls, SSH and reauthentication never count. INSERT OR IGNORE keeps a
            # later explicit show-again preference across every daemon restart.
            old = self.db.execute("SELECT 1 FROM audit WHERE event='owner.login' LIMIT 1").fetchone() is not None
            self.db.execute('INSERT OR IGNORE INTO setup_card VALUES(1,0,?,?)', (int(old), int(not old)))

    def configure(self, origin, bind, fingerprint):
        self.origin = self.bind = self.fingerprint = None
        try:
            parsed = urlsplit(origin)
            address = ipaddress.ip_address(bind)
            if (parsed.scheme != 'https' or parsed.username is not None or parsed.password is not None
                    or parsed.path or parsed.query or parsed.fragment or parsed.port is None
                    or not 1024 <= parsed.port <= 65535 or ipaddress.ip_address(parsed.hostname) != address
                    or address.is_loopback or address.is_unspecified or address.is_multicast
                    or address.is_link_local
                    or not isinstance(fingerprint, str) or not re.fullmatch('[0-9a-f]{64}', fingerprint)):
                return
            self.origin, self.bind, self.fingerprint = origin, str(address), fingerprint
        except (ValueError, TypeError, AttributeError):
            pass

    def first_login(self):
        """Called in the login's existing audit transaction; do not commit here."""
        self.db.execute('UPDATE setup_card SET signed_in=1,show=0,revision=revision+1 WHERE id=1 AND signed_in=0')

    def snapshot(self, *, owner=False):
        revision, signed_in, show = self.db.execute('SELECT revision,signed_in,show FROM setup_card WHERE id=1').fetchone()
        status = 'unavailable'
        if self.listening and self.origin:
            assigned = self.addresses()
            if assigned is not None:
                status = 'ready' if self.bind in assigned else 'address_changed'
        value = {'schema': 1, 'base_url': self.origin if status == 'ready' else None,
                 'certificate_sha256': self.fingerprint if status == 'ready' else None,
                 'owner_signed_in': bool(signed_in), 'show_setup': bool(show),
                 'status': status, 'ts': self.control._utc()}
        if owner:
            value['revision'] = revision
        return value

    def save(self, value):
        need = self.need
        need(isinstance(value, dict) and set(value) == {'revision', 'show_setup'}
             and type(value['revision']) is int and 0 <= value['revision'] < 2**63-1
             and type(value['show_setup']) is bool, 400, 'setup_fields')
        self.control.rate('owner-setup', 12, 60)
        utc = self.control.utc()  # Its high-water persistence must precede this transaction.
        with self.db:
            changed = self.db.execute('UPDATE setup_card SET show=?,revision=revision+1 WHERE id=1 AND revision=?',
                                      (int(value['show_setup']), value['revision'])).rowcount
            need(changed == 1, 409, 'setup_revision_changed')
            self.control.tokens.audit(utc, 'owner.setup', 'shown' if value['show_setup'] else 'hidden')
        return self.snapshot(owner=True)

