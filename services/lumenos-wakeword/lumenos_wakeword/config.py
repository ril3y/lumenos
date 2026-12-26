"""Strict configuration for lumenos-wakeword.

The file is JSON (installed to /etc/lumenos/wakeword.json, root 0644). Unknown keys are
refused, so a typo can never silently keep the default. Missing keys take the defaults
below. Secrets never live here: the control key and the bridge token come from systemd
credentials (see README).
"""
import copy
import ipaddress
import json
import math
import re
from urllib.parse import urlsplit

DEFAULTS = {
    'schema': 1,
    # Model name; its files and hashes come from models.lock.json.
    'model': 'hey_lumen_real',
    # onnx: the locked onnxruntime wheel in vendor/ (build/locks/wakeword-runtime.json). tflite: ai-edge-litert/tflite-runtime (see README).
    'runtime': 'onnx',
    'models_dir': '/opt/lumenos/wakeword/models',
    'threshold': 0.3,
    'refractory_s': 1.5,
    'capture': {
        # alsa: arecord on an ALSA PCM. pipewire: pw-record on a PipeWire node.
        'backend': 'alsa',
        # /etc/asound.conf "mic": softvol (+gain) -> dsnoop -> hw:0,1 (SAI5 I2S mics).
        'device': 'mic',
        'rate': 48000,
        'channels': 2,
        'format': 'S32_LE',
        # The D5 mic notes: treat the stream as mono, channel 0.
        'channel': 0,
    },
    'request': {
        'vad': 'auto',            # auto: webrtcvad if importable, else energy
        # Capture starts AT detection (not after the wake sound), with this much pre-roll.
        'preroll_ms': 500,        # audio before the trigger kept for the request
        'max_s': 15.0,            # hard cap on the whole request WAV (cap 20; bridge takes <= 20.5 s)
        'silence_ms': 1300,       # this much non-speech after speech ends the request (max 3000)
        'start_timeout_s': 6.0,   # no speech within this (from detection) -> give up quietly (max 10)
        # Speech can never START inside these windows (the audio is still kept): the tail of
        # the wake word right after detection, and the wake sound picked up by the mic.
        'start_guard_ms': 400,
        'sound_guard_ms': 700,
        'aggressiveness': 2,      # webrtcvad 0..3
        'energy_margin_db': 9.0,  # energy VAD: speech is this far above the noise floor
    },
    'bridge': {
        'url': None,              # unset -> "Voice bridge not configured"
        'connect_timeout_s': 3.0,
        # wait: send X-Lumen-Wait: 1 so the bridge answers when Hermes is done (<= 90 s) with
        # {"status","request_id","transcript","reason"}; a bridge without it still answers 202.
        'wait': True,
        'timeout_s': 95.0,
        'ca_file': None,          # https: extra trust anchor (e.g. the bridge's self-signed cert)
        'allow_plaintext': False, # http:// only with this set, and only to a LAN address
        'backoff_min_s': 30.0,
        'backoff_max_s': 600.0,
    },
    'notify': {
        # Ordinary feedback toasts ("Listening…"). Never the protected mic indicator.
        # local: the UID-scoped control adapter (INDICATOR-PROTOCOL.md "toast").
        # https-transitional: POST /v1/notify with a cards:write key, for attended bring-up
        #   only. notify.url is NOT checked to be this Mirror; it can point anywhere.
        # log: journal only.
        'backend': 'log',
        'url': None,              # https-transitional only: e.g. https://<mirror-ip>:8443
        'ca_file': '/var/lib/lumenos-control-tls/cert.pem',
        'listening_ttl_s': 5,
    },
    'indicator': {
        # Control's local adapter for the protected mic/recording indicator lease.
        'socket': '/run/lumenos-indicator/wakeword.sock',
        'peer_user': 'lumenos-control',   # the adapter's socket peer must be this user
        'lease_ttl_s': 30,
        # Normal listening needs a 'mic-listening' lease too: without control's protected
        # indicator adapter the service refuses to listen (exit 3). false is a DEVELOPMENT-ONLY
        # attended bypass; never ship it.
        'required_for_listening': True,
    },
    'voice': {
        # Voice states (wake/listening/thinking/answered/error) to control's indicator adapter
        # (op "voice", INDICATOR-PROTOCOL.md) for the Mirror's voice modal. Used only when the
        # adapter exists; a "not visible" reply on wake drops the request and plays no sound.
        'enabled': True,
        # The wake sound plays only after control confirmed the modal is visible.
        'sound': True,
        'sound_device': 'speakers',
    },
    'collect': {
        'enabled': False,
        'spool': '/var/lib/lumenos-wakeword/spool',
        'max_files': 2000,
        'max_bytes': 256 * 1024 * 1024,
    },
}

MODEL_NAME = re.compile(r'[a-z][a-z0-9_]{0,31}\Z')
DEVICE = re.compile(r'[A-Za-z0-9_.:,=-]{1,96}\Z')
FORMATS = {'S16_LE': 2, 'S32_LE': 4}
RATES = (16000, 32000, 48000)


class ConfigError(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise ConfigError(message)


def _pairs(rows):
    out = {}
    for key, value in rows:
        need(key not in out, 'duplicate key %r' % key)
        out[key] = value
    return out


def _number(value, lo, hi, name, integer=False):
    kinds = (int,) if integer else (int, float)
    need(type(value) in kinds and not isinstance(value, bool), '%s must be a number' % name)
    need(math.isfinite(value) and lo <= value <= hi, '%s must be in [%s, %s]' % (name, lo, hi))
    return value


def _path(value, name, optional=False):
    if value is None and optional:
        return None
    need(isinstance(value, str) and value.startswith('/') and '\0' not in value
         and '/../' not in value + '/' and len(value) <= 256, '%s must be an absolute path' % name)
    return value


def lan_address(host):
    """True for an IP literal in a private/link-local range (never a public address)."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    nets = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16', 'fc00::/7', 'fe80::/10')
    return address.is_loopback or any(address in ipaddress.ip_network(n) for n in nets)


def _url(value, name, allow_plaintext):
    if value is None:
        return None
    need(isinstance(value, str) and len(value) <= 256 and value.isprintable(), '%s must be a URL' % name)
    parts = urlsplit(value)
    need(parts.scheme in ('https', 'http') and parts.hostname and not parts.username
         and not parts.password and not parts.query and not parts.fragment, '%s must be http(s)://host[:port]/path' % name)
    if parts.scheme == 'http':
        need(allow_plaintext, '%s: plaintext http needs allow_plaintext' % name)
        need(lan_address(parts.hostname), '%s: plaintext http only to a LAN IP literal' % name)
    try:
        parts.port
    except ValueError:
        raise ConfigError('%s has an invalid port' % name) from None
    return value


def _merge(defaults, value, where):
    need(isinstance(value, dict), '%s must be an object' % where)
    unknown = set(value) - set(defaults)
    need(not unknown, '%s: unknown keys %s' % (where, sorted(unknown)))
    out = copy.deepcopy(defaults)
    for key, item in value.items():
        if isinstance(defaults[key], dict):
            out[key] = _merge(defaults[key], item, where + '.' + key)
        else:
            out[key] = item
    return out


def validate(value):
    cfg = _merge(DEFAULTS, value, 'config')
    need(type(cfg['schema']) is int and cfg['schema'] == 1, 'schema must be 1')
    need(isinstance(cfg['model'], str) and MODEL_NAME.fullmatch(cfg['model']), 'model must be a model name')
    need(cfg['runtime'] in ('onnx', 'tflite'), 'runtime must be onnx or tflite')
    _path(cfg['models_dir'], 'models_dir')
    _number(cfg['threshold'], 0.05, 0.99, 'threshold')
    _number(cfg['refractory_s'], 0.5, 10, 'refractory_s')

    cap = cfg['capture']
    need(cap['backend'] in ('alsa', 'pipewire'), 'capture.backend must be alsa or pipewire')
    need(cap['device'] is None and cap['backend'] == 'pipewire' or isinstance(cap['device'], str)
         and DEVICE.fullmatch(cap['device']) and not cap['device'].startswith('-'), 'capture.device invalid')
    need(cap['rate'] in RATES and type(cap['rate']) is int, 'capture.rate must be one of %s' % (RATES,))
    _number(cap['channels'], 1, 8, 'capture.channels', integer=True)
    need(cap['format'] in FORMATS, 'capture.format must be S16_LE or S32_LE')
    _number(cap['channel'], 0, cap['channels'] - 1, 'capture.channel', integer=True)

    req = cfg['request']
    need(req['vad'] in ('auto', 'webrtc', 'energy'), 'request.vad must be auto, webrtc or energy')
    _number(req['preroll_ms'], 0, 1500, 'request.preroll_ms', integer=True)
    _number(req['max_s'], 1, 20, 'request.max_s')
    _number(req['silence_ms'], 200, 3000, 'request.silence_ms', integer=True)
    _number(req['start_timeout_s'], 0.5, 10, 'request.start_timeout_s')
    _number(req['start_guard_ms'], 0, 1000, 'request.start_guard_ms', integer=True)
    _number(req['sound_guard_ms'], 0, 2000, 'request.sound_guard_ms', integer=True)
    need(req['preroll_ms'] / 1000.0 < req['max_s'], 'request.preroll_ms must be shorter than request.max_s')
    _number(req['aggressiveness'], 0, 3, 'request.aggressiveness', integer=True)
    _number(req['energy_margin_db'], 3, 30, 'request.energy_margin_db')

    br = cfg['bridge']
    need(isinstance(br['allow_plaintext'], bool), 'bridge.allow_plaintext must be a boolean')
    _url(br['url'], 'bridge.url', br['allow_plaintext'])
    _number(br['connect_timeout_s'], 0.5, 10, 'bridge.connect_timeout_s')
    need(isinstance(br['wait'], bool), 'bridge.wait must be a boolean')
    _number(br['timeout_s'], 1, 120, 'bridge.timeout_s')
    _path(br['ca_file'], 'bridge.ca_file', optional=True)
    _number(br['backoff_min_s'], 5, 3600, 'bridge.backoff_min_s')
    _number(br['backoff_max_s'], br['backoff_min_s'], 86400, 'bridge.backoff_max_s')

    no = cfg['notify']
    need(no['backend'] in ('local', 'https-transitional', 'log'), 'notify.backend must be local, https-transitional or log')
    if no['backend'] == 'https-transitional':
        need(no['url'] is not None, 'notify.url is required for https-transitional')
        need(urlsplit(no['url']).scheme == 'https', 'notify.url must be https (the control origin)')
    _url(no['url'], 'notify.url', False)
    _path(no['ca_file'], 'notify.ca_file', optional=True)
    _number(no['listening_ttl_s'], 5, 30, 'notify.listening_ttl_s', integer=True)

    ind = cfg['indicator']
    _path(ind['socket'], 'indicator.socket')
    need(isinstance(ind['peer_user'], str) and re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', ind['peer_user']),
         'indicator.peer_user must be a user name')
    _number(ind['lease_ttl_s'], 5, 120, 'indicator.lease_ttl_s', integer=True)
    need(isinstance(ind['required_for_listening'], bool), 'indicator.required_for_listening must be a boolean')

    vo = cfg['voice']
    need(isinstance(vo['enabled'], bool), 'voice.enabled must be a boolean')
    need(isinstance(vo['sound'], bool), 'voice.sound must be a boolean')
    need(isinstance(vo['sound_device'], str) and DEVICE.fullmatch(vo['sound_device'])
         and not vo['sound_device'].startswith('-'), 'voice.sound_device invalid')

    col = cfg['collect']
    need(isinstance(col['enabled'], bool), 'collect.enabled must be a boolean')
    _path(col['spool'], 'collect.spool')
    _number(col['max_files'], 1, 100000, 'collect.max_files', integer=True)
    _number(col['max_bytes'], 1 << 20, 4 << 30, 'collect.max_bytes', integer=True)
    return cfg


def loads(raw):
    need(isinstance(raw, (bytes, str)) and 0 < len(raw) <= 16384, 'config must be 1..16384 bytes')
    try:
        value = json.loads(raw, object_pairs_hook=_pairs,
                           parse_constant=lambda c: (_ for _ in ()).throw(ConfigError('non-finite number')))
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, ConfigError):
            raise
        raise ConfigError('config is not valid JSON') from None
    return validate(value)


def load(path):
    with open(path, 'rb') as handle:
        return loads(handle.read(16385))
