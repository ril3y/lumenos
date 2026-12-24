"""Voice ("Hey Lumen") owner settings: the field policy shared by the web routes and the root
helper, and the root-side store that writes the wake-word config, its bridge token credential
and its network drop-in. Every write is validated by the wake-word daemon's own validator
(lumenos_wakeword/config.py) before anything is replaced.

No network input names a path, unit or file. The token is write-only: it is never read back,
returned or logged; status reports only whether one is stored.
"""
import importlib.util
import ipaddress
import json
import math
import os
from pathlib import Path
import stat
import subprocess
from urllib.parse import urlsplit

spec = importlib.util.spec_from_file_location('voice_services', Path(__file__).with_name('service_policy.py'))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
require, ServiceError = S.require, S.ServiceError

# Owner-page ranges (narrower than the daemon validator's where the contract says so).
LIMITS = {'threshold': (0.2, 0.6), 'start_timeout_s': (1.0, 10.0), 'silence_ms': (300, 3000)}
DEFAULTS = {'threshold': 0.3, 'bridge_url': None, 'start_timeout_s': 6.0, 'silence_ms': 1300}
FIELDS = set(DEFAULTS)
TOKEN_MAX = 512
CONFIG = Path('/etc/lumenos/wakeword.json')
CREDENTIAL = Path('/etc/credstore/lumenos-wakeword.bridge-token')
DROPIN = Path('/etc/systemd/system/lumenos-wakeword.service.d/50-network.conf')
VALIDATOR = Path('/opt/lumenos/wakeword/lumenos_wakeword/config.py')
LAN = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', 'fc00::/7', 'fe80::/10')


def number(value, low, high, integer=False):
    kinds = (int,) if integer else (int, float)
    return type(value) in kinds and math.isfinite(value) and low <= value <= high


def bridge_host(url):
    """The bridge's IP literal. https may go anywhere routable; http only to a LAN IP literal.
    Hostnames are refused: the daemon's sandbox allows exactly one address (IPAddressAllow)."""
    require(isinstance(url, str) and 0 < len(url) <= 256 and url.isprintable() and url.strip() == url, 'voice_bridge_invalid')
    parts = urlsplit(url)
    require(parts.scheme in ('https', 'http') and parts.hostname and not parts.username and not parts.password
            and not parts.query and not parts.fragment, 'voice_bridge_invalid')
    try:
        parts.port
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        raise ServiceError('voice_bridge_ip_required') from None
    require(not address.is_unspecified and not address.is_multicast, 'voice_bridge_invalid')
    if parts.scheme == 'http':
        require(address.is_loopback or any(address in ipaddress.ip_network(n) for n in LAN), 'voice_bridge_plaintext_lan_only')
    return address


def fields(value):
    """The owner's settings, exact keys, typed and bounded. Returns a normalized copy."""
    require(isinstance(value, dict) and set(value) == FIELDS, 'voice_fields_invalid')
    require(number(value['threshold'], *LIMITS['threshold']), 'voice_threshold_invalid')
    require(number(value['start_timeout_s'], *LIMITS['start_timeout_s']), 'voice_timing_invalid')
    require(number(value['silence_ms'], *LIMITS['silence_ms'], integer=True), 'voice_timing_invalid')
    require(value['bridge_url'] is not None, 'voice_bridge_required')
    bridge_host(value['bridge_url'])
    return {'threshold': float(value['threshold']), 'bridge_url': value['bridge_url'],
            'start_timeout_s': float(value['start_timeout_s']), 'silence_ms': value['silence_ms']}


def token_ok(value):
    return isinstance(value, str) and 8 <= len(value) <= TOKEN_MAX and value.isprintable() and not any(c.isspace() for c in value)


def build_config(settings):
    """The whole wakeword.json the owner page owns. Everything else is the daemon's default."""
    return {'schema': 1, 'threshold': settings['threshold'],
            'request': {'start_timeout_s': settings['start_timeout_s'], 'silence_ms': settings['silence_ms']},
            'bridge': {'url': settings['bridge_url'], 'allow_plaintext': urlsplit(settings['bridge_url']).scheme == 'http'},
            'notify': {'backend': 'local'}}


def settings_from(cfg):
    return {'threshold': cfg['threshold'], 'bridge_url': cfg['bridge']['url'],
            'start_timeout_s': cfg['request']['start_timeout_s'], 'silence_ms': cfg['request']['silence_ms']}


def network_dropin(settings):
    address = bridge_host(settings['bridge_url'])
    return ('# Written by the LumenOS owner Voice settings. The unit denies all other IP traffic.\n'
            '[Service]\nIPAddressAllow=' + address.compressed + '\n').encode()


def load_validator(path=VALIDATOR, owner=0):
    """The installed daemon's validator, only from a root-owned, non-writable file."""
    path = Path(path)
    fd = S.directory(path.parent, owner)
    try:
        raw = S.read_at(fd, path.name, owner, 65536)
    except OSError:
        raise ServiceError('voice_validator_unavailable') from None
    finally:
        os.close(fd)
    module = type(S)('lumenos_wakeword_config')
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    require(callable(getattr(module, 'loads', None)) and callable(getattr(module, 'validate', None)), 'voice_validator_unavailable')
    return module


class Systemctl:
    def daemon_reload(self):
        try:
            result = subprocess.run(['/usr/bin/systemctl', '--no-pager', '--no-ask-password', 'daemon-reload'], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={'PATH': '/usr/bin', 'LANG': 'C'}, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise ServiceError('voice_reload_failed') from None
        require(result.returncode == 0, 'voice_reload_failed')


class Store:
    def __init__(self, *, config=CONFIG, credential=CREDENTIAL, dropin=DROPIN, validator=VALIDATOR, owner=0, privacy=None, systemd=None):
        self.config, self.credential, self.dropin = Path(config), Path(credential), Path(dropin)
        self.validator, self.owner = Path(validator), owner
        self.privacy = privacy or S.PrivacyPolicy(owner=owner)
        self.systemd = systemd or Systemctl()

    def _read(self, path, limit):
        try:
            fd = S.directory(path.parent, self.owner)
        except FileNotFoundError:
            return None
        try:
            return S.read_at(fd, path.name, self.owner, limit)
        except FileNotFoundError:
            return None
        finally:
            os.close(fd)

    def _present(self, path, mode):
        try:
            fd = S.directory(path.parent, self.owner)
        except (FileNotFoundError, ServiceError):
            return False
        try:
            st = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
            return stat.S_ISREG(st.st_mode) and st.st_uid == self.owner and stat.S_IMODE(st.st_mode) == mode and st.st_size > 0
        except FileNotFoundError:
            return False
        finally:
            os.close(fd)

    def status(self):
        try:
            raw = self._read(self.config, 16384)
            settings, error = (settings_from(load_validator(self.validator, self.owner).loads(raw)), None) if raw else (None, None)
        except (ServiceError, OSError, ValueError, KeyError, TypeError):
            settings, error = None, 'voice_config_invalid'
        return {'configured': settings is not None, 'settings': settings, 'config_error': error,
                'token_set': self._present(self.credential, 0o600), 'microphone_allowed': self.privacy.allowed('microphone')}

    def _replace(self, path, raw, mode, directory_mode=0o755):
        fd = S.directory(path.parent, self.owner, create=True)
        try:
            tmp = '.voice-' + os.urandom(8).hex() + '.tmp'
            file = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=fd)
            try:
                S.write_all(file, raw)
                os.fchmod(file, mode)
                os.fsync(file)
                os.rename(tmp, path.name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                os.close(file)
                try:
                    os.unlink(tmp, dir_fd=fd)
                except FileNotFoundError:
                    pass
            os.fsync(fd)
        finally:
            os.close(fd)

    def _remove(self, path):
        try:
            fd = S.directory(path.parent, self.owner)
        except FileNotFoundError:
            return
        try:
            os.unlink(path.name, dir_fd=fd)
            os.fsync(fd)
        except FileNotFoundError:
            pass
        finally:
            os.close(fd)

    def configure(self, value):
        """{settings, token?, clear_token?} -> status. Microphone master must be allowed."""
        require(isinstance(value, dict) and 'settings' in value and set(value) <= {'settings', 'token', 'clear_token'}, 'voice_fields_invalid')
        settings = fields(value['settings'])
        token = value.get('token')
        require(token is None or token_ok(token), 'voice_token_invalid')
        require(value.get('clear_token', False) in (True, False) and not (token is not None and value.get('clear_token')), 'voice_fields_invalid')
        require(self.privacy.allowed('microphone'), 'voice_microphone_blocked')
        raw = (json.dumps(build_config(settings), sort_keys=True, indent=2) + '\n').encode()
        validator = load_validator(self.validator, self.owner)
        try:
            validator.loads(raw)
        except ValueError:
            raise ServiceError('voice_config_invalid') from None
        dropin = network_dropin(settings)
        if token is not None:
            self._replace(self.credential, token.encode() + b'\n', 0o600)
        elif value.get('clear_token'):
            self._remove(self.credential)
        self._replace(self.dropin, dropin, 0o644)
        self._replace(self.config, raw, 0o644)
        self.systemd.daemon_reload()
        return self.status()
