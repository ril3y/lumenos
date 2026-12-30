"""Default-denied camera state machine; only the root platform adapter may issue authority.

No HTTP/app/MCP entry point and no production capability advertisement live here.
Disk/audit jobs never run under the state lock or in the lease watchdog thread.
"""
from concurrent.futures import Future
from collections import OrderedDict
import copy
import json
import math
import os
from pathlib import Path
import queue
import re
import secrets
import signal
import stat
import subprocess
import sys
import threading
import time

import mp4
import storage
import wire

HEX32 = re.compile(r'[0-9a-f]{32}\Z')
HEX64 = re.compile(r'[0-9a-f]{64}\Z')
UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z')
KINDS = ('preview', 'capture')
LIMITS = {'recordMaxS': 20, 'clipsMax': 50, 'capturesMB': 256, 'captureBytesMax': 24 * 1024 * 1024}
ACTION_TTL, PREVIEW_MAX, SOURCE_STALL, READY_WAIT, FINALIZE_GRACE = 10.0, 300.0, 2.0, 3.0, 3.0


class CameraError(ValueError):
    pass


def need(value, reason):
    if not value:
        raise CameraError(reason)


def exact(value, fields):
    need(type(value) is dict and set(value) == set(fields), 'camera_fields_invalid')


def ident(value, regex=HEX32):
    need(type(value) is str and regex.fullmatch(value), 'camera_id_invalid')
    return value


def integer(value, low=0, high=2 ** 53 - 1):
    need(type(value) is int and low <= value <= high, 'camera_integer_invalid')
    return value


def number(value, low, high):
    need(type(value) in (int, float) and low <= value <= high and math.isfinite(value), 'camera_number_invalid')
    return value


def epoch(value):
    need(type(value) is str and 0 < len(value) <= 128 and '\0' not in value, 'camera_epoch_invalid')
    return value


class Authority:
    """An ephemeral, <=5 s root-issued state snapshot. Default denial survives broker restart.

    It is an internal adapter, not a client-supplied `current: true` assertion. Revision equality
    does not renew time; a root heartbeat needs a newer revision and absolute expiry.
    """
    def __init__(self, boot, clock=time.monotonic, grant_floors=None):
        self.boot, self.clock = boot, clock
        self.value, self.canonical = None, None
        self.retired_generations = set()
        self.grant_floors = dict(grant_floors or {})

    def replace(self, value):
        exact(value, ('boot', 'control_generation', 'revision', 'expires_ns', 'privacy_gen', 'camera_allowed', 'owners', 'grants'))
        need(value['boot'] == self.boot, 'camera_boot_changed')
        ident(value['control_generation']); integer(value['revision'], 1); integer(value['privacy_gen'])
        integer(value['expires_ns'], 1, 2 ** 63 - 1)
        now = int(self.clock() * 1_000_000_000)
        need(now < value['expires_ns'] <= now + 5_000_000_000, 'camera_authority_expired')
        need(type(value['camera_allowed']) is bool and type(value['owners']) is dict and len(value['owners']) <= 8
             and type(value['grants']) is dict and len(value['grants']) <= 8, 'camera_authority_invalid')
        for owner, auth_epoch in value['owners'].items():
            ident(owner, HEX64); epoch(auth_epoch)
        for installation, grant in value['grants'].items():
            ident(installation)
            exact(grant, ('digest', 'revision', 'capabilities', 'exceptions', 'limits'))
            ident(grant['digest'], HEX64); integer(grant['revision'], 1)
            need(grant['revision'] >= self.grant_floors.get(installation, 0), 'camera_authority_stale')
            for field, allowed in [('capabilities', ('camera:preview', 'camera:record')),
                                   ('exceptions', ('camera-without-indicator',))]:
                items = grant[field]
                need(type(items) is list and all(type(x) is str and x in allowed for x in items)
                     and len(set(items)) == len(items), 'camera_authority_invalid')
            if 'camera:record' in grant['capabilities']:
                exact(grant['limits'], LIMITS)
                for key, ceiling in LIMITS.items():
                    number(grant['limits'][key], 0.001 if key == 'recordMaxS' else 1, ceiling)
                    if key != 'recordMaxS':
                        integer(grant['limits'][key], 1, ceiling)
            else:
                need(grant['limits'] == {}, 'camera_authority_invalid')
        raw = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)
        need(len(raw) <= 3600, 'camera_authority_too_large')
        need(len(set(self.grant_floors) | set(value['grants'])) <= 4096, 'camera_authority_capacity')
        current = self.value
        if current is not None and current['control_generation'] == value['control_generation']:
            need(value['revision'] >= current['revision'], 'camera_authority_stale')
            if value['revision'] == current['revision']:
                need(raw == self.canonical, 'camera_authority_conflict')
                return False
            need(value['privacy_gen'] >= current['privacy_gen'], 'camera_authority_stale')
            need(value['camera_allowed'] == current['camera_allowed'] or value['privacy_gen'] > current['privacy_gen'],
                 'camera_authority_stale')
        elif current is not None:
            need(value['control_generation'] not in self.retired_generations and len(self.retired_generations) < 64,
                 'camera_authority_stale')
            self.retired_generations.add(current['control_generation'])
        self.value, self.canonical = copy.deepcopy(value), raw
        self.grant_floors.update({k: v['revision'] for k, v in value['grants'].items()})
        return True

    def binding(self, installation, owner, auth_epoch, *, acquisition):
        ident(installation); ident(owner, HEX64); epoch(auth_epoch)
        value = self.value
        need(value is not None and int(self.clock() * 1_000_000_000) < value['expires_ns'], 'camera_authority_expired')
        need(value['owners'].get(owner) == auth_epoch, 'camera_owner_expired')
        grant = value['grants'].get(installation)
        need(grant is not None, 'camera_grant_missing')
        if acquisition:
            need(value['camera_allowed'], 'camera_blocked')
            need('camera-without-indicator' in grant['exceptions'], 'app_camera_indicator_unavailable')
        return {'installation': installation, 'owner_session_id': owner, 'owner_epoch': auth_epoch,
                'grant_revision': grant['revision'], 'digest': grant['digest'], 'privacy_gen': value['privacy_gen'],
                'boot': self.boot, 'control_generation': value['control_generation']}, copy.deepcopy(grant)

    def recheck(self, binding, kind=None, *, delivery=False):
        current, grant = self.binding(binding['installation'], binding['owner_session_id'], binding['owner_epoch'],
                                      acquisition=not delivery)
        fields = ('installation', 'owner_session_id', 'owner_epoch', 'grant_revision', 'digest', 'boot', 'control_generation')
        if not delivery:
            fields += ('privacy_gen',)
        need(all(binding[k] == current[k] for k in fields), 'camera_binding_changed')
        cap = 'camera:record' if delivery or kind == 'capture' else 'camera:preview'
        need(cap in grant['capabilities'], 'camera_grant_missing')
        return grant


class Lane:
    """A small I/O queue: a stuck disk/audit cannot hold the lease/authority state lock."""
    def __init__(self, limit=3):
        self.queue = queue.Queue(limit)
        self.closed = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            try:
                future, call = self.queue.get(timeout=0.1)
            except queue.Empty:
                if self.closed:
                    return
                continue
            try:
                future.set_result(call())
            except BaseException as exc:
                future.set_exception(exc)
            finally:
                self.queue.task_done()

    def submit(self, call):
        need(not self.closed, 'camera_io_closed')
        future = Future()
        try:
            self.queue.put_nowait((future, call))
        except queue.Full:
            raise CameraError('camera_io_busy') from None
        return future

    def close(self):
        self.closed = True


class Audit:
    def __init__(self, root):
        self.root, self.lane, self.failed = Path(root), Lane(32), False

    def _write(self, event):
        raw = json.dumps(event, separators=(',', ':'), allow_nan=False).encode() + b'\n'
        need(len(raw) <= 2048, 'camera_audit_invalid')
        path = self.root / 'audit.jsonl'
        if path.exists() and path.stat().st_size + len(raw) > 4 * 1024 * 1024:
            os.replace(path, self.root / 'audit.previous.jsonl')
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            view = memoryview(raw)
            while view:
                count = os.write(fd, view)
                need(count > 0, 'camera_audit_failed')
                view = view[count:]
            os.fsync(fd)
        finally:
            os.close(fd)

    def intent(self, event):
        try:
            self.lane.submit(lambda: self._write(event)).result(timeout=0.5)
        except BaseException:
            self.failed = True
            raise CameraError('camera_audit_unavailable') from None

    def attempt(self, event):
        try:
            def write():
                try:
                    self._write(event)
                except BaseException:
                    self.failed = True
            self.lane.submit(write)
        except CameraError:
            self.failed = True

    def close(self):
        self.lane.close()


class ProcessWorker:
    def __init__(self, kind):
        self.proc = subprocess.Popen([sys.executable, '-I', '-B', str(Path(__file__).with_name('worker.py')), kind],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     start_new_session=True, close_fds=True,
                                     env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        os.set_blocking(self.proc.stdout.fileno(), False)
        self.decoder, self.eof = wire.Decoder(), False
        self.pid = self.proc.pid

    def events(self):
        result = []
        for _ in range(8):
            item = self.decoder.pop()
            if item is not None:
                result.append(item)
                continue
            if self.eof:
                need(not self.decoder.buffer, 'camera_worker_truncated')
                break
            try:
                raw = os.read(self.proc.stdout.fileno(), min(64 * 1024, wire.FRAME_MAX - len(self.decoder.buffer)))
            except BlockingIOError:
                break
            if raw:
                self.decoder.feed(raw)
            else:
                self.eof = True
        return result

    def signal(self, value):
        # poll() below keeps an exited leader unreaped, holding its pid/pgid identity until close.
        try:
            os.killpg(self.proc.pid, value)
        except ProcessLookupError:
            pass

    def poll(self):
        info = os.waitid(os.P_PID, self.proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if info is None:
            return None
        return info.si_status if info.si_code == os.CLD_EXITED else -info.si_status

    def close(self):
        self.proc.wait()
        self.proc.stdout.close()


class Broker:
    def __init__(self, catalog, boot, *, qualified=False, clock=time.monotonic, worker_factory=ProcessWorker,
                 audit=None, lane=None, cgroup_members=None):
        need(type(boot) is str and UUID.fullmatch(boot), 'camera_boot_invalid')
        self.catalog, self.boot, self.clock = catalog, boot, clock
        self.qualified, self.worker_factory = qualified, worker_factory
        self.instance = secrets.token_hex(16)
        floors = {}
        for row in catalog.rows.values():
            floors[row['installation']] = max(floors.get(row['installation'], 0), row['grant_revision'])
        self.authority = Authority(boot, clock, floors)
        self.audit = audit or Audit(catalog.root)
        self.lane = lane or Lane()
        self.lock = threading.RLock()
        self.live, self.actions, self.terminal = None, {}, None
        self.history = OrderedDict()
        self.cleanup = []
        self.denied_installations, self.denied_captures, self.revoked = set(), set(), {}
        self.pin_requests = {}
        self.pin_cleanup = set()
        self.closed = False
        self.cgroup_members = cgroup_members or (lambda: {os.getpid()})

    def _instance(self, value):
        need(value == self.instance, 'camera_broker_changed')

    def _bound(self, session):
        need(self.live is not None and session == self.live['id'], 'camera_session_gone')
        return self.live

    def _fence(self, session, reason, *, finalize=False):
        if session['state'] in ('stopping', 'finalizing', 'uncertain'):
            if not finalize:
                session['discard'] = True
                session['cancel'].set()
                session['reason'] = reason
                if session['state'] == 'finalizing':
                    session['state'] = 'stopping'
                    session['term_sent'] = False
            return
        session.update(state='finalizing' if finalize and session['kind'] == 'capture' else 'stopping',
                       reason=reason, discard=not finalize, stopping=self.clock(), accepting=False)
        session['cancel'].set() if not finalize else None

    def _cleanup_task(self, installation, capture=None):
        # Authority has already been denied under the state lock. This task must never
        # hold that lock while waiting for storage or audit.
        def run():
            self.catalog.close_pins(installation)
            self.catalog.erase(installation, capture)
            self._try_audit({'event': 'camera.erase', 'installation': installation, 'capture': capture})
        if any(t['installation'] == installation and t['capture'] == capture for t in self.cleanup):
            return
        need(len(self.cleanup) < 16, 'camera_cleanup_busy')
        self.cleanup.append({'installation': installation, 'capture': capture, 'call': run, 'future': None})

    def _try_audit(self, event):
        try:
            self.audit.attempt(event)
        except BaseException:
            self.audit.failed = True

    def _allow_installation(self, installation):
        ident(installation)
        need(installation not in self.denied_installations, 'camera_retiring')
        grant = (self.authority.value or {}).get('grants', {}).get(installation)
        need(grant is not None and grant['revision'] > self.revoked.get(installation, 0), 'camera_grant_missing')

    def _capture_pending(self, installation, capture_id):
        with self.lock:
            return bool(self.live and self.live['binding']['installation'] == installation
                        and self.live.get('capture_id') == capture_id)

    def _drain_denied_pins(self):
        if self.live and self.live['worker'] is not None:
            return
        for token in self.pin_cleanup:
            self.catalog.pin_close(token)
        self.pin_cleanup.clear()

    def snapshot(self, value):
        with self.lock:
            need(not self.closed, 'camera_broker_stopped')
            previous = self.authority.value
            # Validate without publishing a partial authority transaction. Capacity
            # refusal must not admit the new snapshot/expiry then lose deletions.
            proposed = copy.copy(self.authority)
            proposed.grant_floors = dict(self.authority.grant_floors)
            proposed.retired_generations = set(self.authority.retired_generations)
            changed = proposed.replace(value)
            if not changed:
                return
            affected = [installation for installation, grant in (previous or {}).get('grants', {}).items()
                        if installation in value['grants'] and
                        (value['grants'][installation]['digest'], value['grants'][installation]['revision']) !=
                        (grant['digest'], grant['revision'])]
            missing = [installation for installation in affected
                       if not any(t['installation'] == installation and t['capture'] is None for t in self.cleanup)]
            need(len(self.cleanup) + len(missing) <= 16, 'camera_cleanup_busy')
            self.authority = proposed
            for action, record in list(self.actions.items()):
                try:
                    self.authority.recheck(record['binding'], record['kind'])
                except CameraError:
                    del self.actions[action]
            if self.live:
                try:
                    self.authority.recheck(self.live['binding'], self.live['kind'])
                except CameraError:
                    self._fence(self.live, 'authority_changed')
            if previous:
                for installation, grant in previous['grants'].items():
                    current = value['grants'].get(installation)
                    # A bounded authority projection may omit an idle app; omission denies
                    # access but is not an instruction to erase its retained recordings.
                    if current is not None and (current['digest'], current['revision']) != (grant['digest'], grant['revision']):
                        self.denied_installations.add(installation)
                        self._cleanup_task(installation)
            # A pure heartbeat preserves valid pins; privacy/control changes fence old streams.
            all_pins = previous and (previous['privacy_gen'], previous['control_generation']) != (value['privacy_gen'], value['control_generation'])
            with self.catalog.pin_lock:
                for token, pin in list(self.catalog.pins.items()):
                    try:
                        need(not all_pins and pin.get('authority') is not None, 'camera_binding_changed')
                        self.authority.recheck(pin['authority'], delivery=True)
                    except CameraError:
                        pin['denied'] = True
                        self.pin_cleanup.add(token)
            self._drain_denied_pins()

    def prepare(self, action, kind, installation, owner, owner_epoch, seconds=None, expires_ns=None):
        ident(action); need(kind in KINDS, 'camera_kind_invalid')
        with self.lock:
            need(not self.closed, 'camera_broker_stopped')
            self._allow_installation(installation)
            binding, grant = self.authority.binding(installation, owner, owner_epoch, acquisition=True)
            self.authority.recheck(binding, kind)
            if kind == 'capture':
                number(seconds, 0.001, grant['limits']['recordMaxS'])
            else:
                need(seconds is None, 'camera_seconds_invalid')
            now = self.clock()
            if expires_ns is None:  # local trusted test caller; IPC always supplies the root-issued expiry
                expires_ns = int((now + ACTION_TTL) * 1e9)
            integer(expires_ns, 1, 2 ** 63 - 1)
            need(int(now * 1e9) < expires_ns <= int((now + ACTION_TTL) * 1e9), 'camera_action_expired')
            for token in list(self.actions):
                if now >= self.actions[token]['expiry']:
                    del self.actions[token]
            desired = {'binding': binding, 'kind': kind, 'seconds': seconds, 'expires_ns': expires_ns}
            if action in self.actions:
                saved = self.actions[action]
                need(all(saved[k] == v for k, v in desired.items()), 'camera_action_conflict')
                return {'action_id': action, 'expires_in': max(0, saved['expiry'] - now)}
            need(len(self.actions) < 32, 'camera_action_busy')
            self.actions[action] = {**desired, 'expiry': expires_ns / 1e9, 'used': None}
            return {'action_id': action, 'expires_in': expires_ns / 1e9 - now}

    def open(self, action, lease_s):
        number(lease_s, 0.5, 5)
        with self.lock:
            need(not self.closed, 'camera_broker_stopped')
            record = self.actions.get(ident(action))
            need(record is not None and self.clock() < record['expiry'], 'camera_action_expired')
            if record['used']:
                need(self.live is not None and self.live['id'] == record['used'], 'camera_action_used')
                self._positive(self.live)
                return self.session_status(self.live)
            need(self.live is None, 'camera_retiring' if self.live and self.live['state'] in ('stopping', 'finalizing', 'uncertain') else 'camera_busy')
            self.authority.recheck(record['binding'], record['kind'])
            now = self.clock()
            session = {'id': secrets.token_hex(16), 'kind': record['kind'], 'action': action,
                       'binding': copy.deepcopy(record['binding']), 'seconds': record['seconds'], 'state': 'allocated',
                       'allocated': now, 'lease_end': now + lease_s, 'lease_s': lease_s, 'preview_end': now + PREVIEW_MAX,
                       'worker': None, 'jobs': [], 'prep': None, 'recorder': None, 'poster': None,
                       'cancel': threading.Event(), 'source_seq': 0, 'source_pts': None, 'last_source': None,
                       'jpeg': None, 'jpeg_seq': 0, 'capture_ready': False, 'accepting': False,
                       'term_sent': False, 'kill_sent': False, 'discard': False, 'reason': None, 'transition': None}
            session['eos'] = False
            session['jpeg_pts'] = None
            record['used'] = session['id']
            self.live = session
            return self.session_status(session)

    def start(self, token):
        with self.lock:
            session = self._bound(token)
            self._positive(session)
            need(self.qualified, 'camera_unqualified')
            if session['state'] != 'allocated':
                need(session['state'] in ('starting', 'preview', 'capture'), 'camera_retiring')
                return self.session_status(session)
            grant = self.authority.recheck(session['binding'], session['kind'])
            session['state'] = 'starting'
            def prep():
                if session['kind'] == 'capture':
                    self.catalog.reserve(session['id'], session['binding']['installation'], grant['limits'])
                if session['cancel'].is_set():
                    raise CameraError('camera_cancelled')
                self.audit.intent({'event': 'camera.intent', 'kind': session['kind'], 'session': session['id'],
                                   'installation': session['binding']['installation'], 'action': session['action'],
                                   'grant_revision': session['binding']['grant_revision'],
                                   'exception': 'camera-without-indicator'})
                if session['kind'] == 'capture':
                    root = self.catalog.root / 'pending'
                    session['recorder'] = mp4.Recorder(root / (session['id'] + '.mdat.part'),
                                                      root / (session['id'] + '.mp4.part'), grant['limits']['captureBytesMax'])
                return True
            try:
                session['prep'] = self.lane.submit(prep)
            except CameraError:
                self._fence(session, 'camera_io_busy')
                raise
            return self.session_status(session)

    def _positive(self, session):
        need(not self.closed, 'camera_broker_stopped')
        self._allow_installation(session['binding']['installation'])
        need(self.clock() < session['lease_end'], 'camera_lease_expired')
        need(session['state'] not in ('stopping', 'finalizing', 'uncertain'), 'camera_retiring')
        self.authority.recheck(session['binding'], session['kind'])

    def renew(self, token, lease_s):
        number(lease_s, 0.5, 5)
        with self.lock:
            session = self._bound(token)
            try:
                self._positive(session)
            except CameraError:
                self._fence(session, 'lease_or_authority_expired')
                raise
            session['lease_s'] = lease_s
            session['lease_end'] = min(self.clock() + lease_s, session['preview_end'] if session['kind'] == 'preview'
                                       else session.get('acquire_end', float('inf')))
            return self.session_status(session)

    def stop(self, token):
        ident(token)
        with self.lock:
            if self.live is None or self.live['id'] != token:
                result = self.history.get(token)
                need(result is not None, 'camera_session_gone')
                return copy.deepcopy(result)
            session = self._bound(token)
            self._fence(session, 'owner_stop', finalize=True)
            return self.session_status(session)

    def abort(self, token):
        """Platform all-or-cleanup failure, unlike owner Stop: discard only this session."""
        ident(token)
        with self.lock:
            if self.live is not None and self.live['id'] == token:
                self._fence(self.live, 'action_failed')
                return self.session_status(self.live)
            result = self.history.get(token)
            need(result is not None, 'camera_session_gone')
            capture = result.get('capture')
            if capture:
                self.denied_captures.add(capture['installation'] + '.' + capture['id'])
                self._cleanup_task(capture['installation'], capture['id'])
                result['capture'], result['reason'] = None, 'action_failed'
            return copy.deepcopy(result)

    def transition(self, token, action, seconds):
        with self.lock:
            session = self._bound(token)
            if session['transition'] and session['transition']['action'] == action:
                need(session['transition']['seconds'] == seconds, 'camera_action_conflict')
                return self.session_status(session)
            self._positive(session)
            need(session['kind'] == 'preview', 'camera_transition_invalid')
            record = self.actions.get(ident(action))
            need(record is not None and not record['used'] and self.clock() < record['expiry']
                 and record['kind'] == 'capture' and record['binding'] == session['binding']
                 and record['seconds'] == seconds, 'camera_action_invalid')
            self.authority.recheck(record['binding'], 'capture')
            record['used'] = session['id']
            session['transition'] = {'action': action, 'seconds': seconds, 'lease_end': self.clock() + session['lease_s']}
            self._fence(session, 'transition')
            return self.session_status(session)

    def frame(self, token, owner, owner_epoch, after):
        integer(after)
        with self.lock:
            session = self._bound(token)
            self._positive(session)
            need(session['kind'] == 'preview' and owner == session['binding']['owner_session_id']
                 and owner_epoch == session['binding']['owner_epoch'], 'camera_owner_expired')
            need(session['jpeg'] is not None and session['jpeg_seq'] > after
                 and self.clock() - session['last_source'] <= 1, 'camera_frame_unavailable')
            return {'seq': session['jpeg_seq']}, session['jpeg']

    def _event(self, session, header, payload):
        need(type(header.get('t')) is str, 'camera_worker_protocol')
        kind = header['t']
        common = {'t', 'payload_bytes'}
        if kind == 'source':
            exact(header, common | {'seq', 'pts_ns', 'monotonic_ns'})
            integer(header['seq'], 1); integer(header['pts_ns'], 0, 2 ** 63 - 1)
            integer(header['monotonic_ns'], 1, 2 ** 63 - 1)
            now_ns = int(self.clock() * 1e9)
            need(not payload and header['seq'] > session['source_seq']
                 and (session['source_pts'] is None or header['pts_ns'] > session['source_pts'])
                 and 0 <= now_ns - header['monotonic_ns'] <= 2_000_000_000, 'camera_worker_stale')
            session['source_seq'], session['source_pts'] = header['seq'], header['pts_ns']
            session['last_source'] = header['monotonic_ns'] / 1e9
        elif kind == 'codec':
            exact(header, common)
            need(session['kind'] == 'capture' and session['recorder'] is not None, 'camera_worker_protocol')
            session['jobs'].append(('codec', self.lane.submit(lambda: session['recorder'].set_codec(payload))))
        elif kind in ('jpeg', 'packet', 'poster'):
            exact(header, common | {'pts_ns'})
            integer(header['pts_ns'], 0, 2 ** 63 - 1)
            need(session['last_source'] is not None and self.clock() - session['last_source'] <= SOURCE_STALL, 'camera_worker_stale')
            if kind == 'jpeg':
                need(session['kind'] == 'preview' and payload[:2] == b'\xff\xd8' and payload[-2:] == b'\xff\xd9'
                     and 0 < len(payload) <= wire.JPEG_MAX
                     and (session['jpeg_pts'] is None or header['pts_ns'] > session['jpeg_pts']), 'camera_jpeg_invalid')
                session['jpeg_seq'] += 1
                session['jpeg_pts'] = header['pts_ns']
                session['jpeg'] = payload
            elif kind == 'packet':
                need(session['kind'] == 'capture' and session['recorder'] is not None, 'camera_worker_protocol')
                def write():
                    if session['cancel'].is_set():
                        raise CameraError('camera_cancelled')
                    session['recorder'].sample(payload, header['pts_ns'])
                session['jobs'].append(('packet', self.lane.submit(write)))
            else:
                need(session['kind'] == 'capture' and session['poster'] is None and len(payload) <= mp4.POSTER_MAX
                     and payload[:2] == b'\xff\xd8' and payload[-2:] == b'\xff\xd9', 'camera_poster_invalid')
                path = self.catalog.root / 'pending' / (session['id'] + '.jpg.part')
                def poster():
                    if session['cancel'].is_set():
                        raise CameraError('camera_cancelled')
                    out = mp4.CountedFile(path, mp4.POSTER_MAX)
                    try:
                        out.write(payload); out.close(sync=True)
                    finally:
                        out.close()
                session['poster'] = path
                session['jobs'].append(('poster', self.lane.submit(poster)))
        else:
            need(kind == 'eos' and set(header) == common and not payload, 'camera_worker_protocol')
            session['eos'] = True

    def _dispose(self, session, publish):
        recorder = session['recorder']
        result = None
        try:
            if publish:
                need(recorder is not None, 'capture_empty')
                recorder.finish()
                if session['cancel'].is_set():
                    raise CameraError('camera_cancelled')
                result = self.catalog.publish(session['id'], session['capture_id'], recorder.final_part,
                                              session['poster'], seconds=recorder.seconds,
                                              shorter=session['reason'] == 'owner_stop', digest=session['binding']['digest'],
                                              grant_revision=session['binding']['grant_revision'])
                if session['cancel'].is_set():
                    self.catalog.erase(session['binding']['installation'], session['capture_id'])
                    result = None
        except (mp4.CaptureError, CameraError) as exc:
            # Predictable cap/format/cancellation failure is clean if the finally cleanup succeeds.
            result = None
            reason = str(exc)
            if not session['cancel'].is_set():
                session['reason'] = reason if re.fullmatch(r'[a-z0-9_]{1,80}', reason) else 'camera_finalize_failed'
        finally:
            if recorder:
                recorder.close()
            for suffix in ('mdat', 'mp4', 'jpg', 'commit'):
                (self.catalog.root / 'pending' / (session['id'] + '.' + suffix + '.part')).unlink(missing_ok=True)
            self.catalog.release(session['id'])
        return result

    def tick(self):
        """Watchdog never waits on audit, file writes, fsync or worker reap."""
        with self.lock:
            self.catalog.expire()
            if self.authority.value is not None and int(self.clock() * 1e9) >= self.authority.value['expires_ns']:
                with self.catalog.pin_lock:
                    for token, pin in self.catalog.pins.items():
                        pin['denied'] = True
                        self.pin_cleanup.add(token)
                self.actions.clear()
            self._drain_denied_pins()
            for task in list(self.cleanup):
                future = task['future']
                relevant = (self.live and self.live['binding']['installation'] == task['installation']
                            and (task['capture'] is None or self.live.get('capture_id') == task['capture']))
                if future is None and not (relevant and self.live['worker'] is not None):
                    try:
                        task['future'] = self.lane.submit(task['call'])
                    except CameraError:
                        continue
                elif future is not None and future.done():
                    if future.exception() is None:
                        self.cleanup.remove(task)
                        if not any(x['installation'] == task['installation'] for x in self.cleanup):
                            self.denied_installations.discard(task['installation'])
                        if task['capture']:
                            self.denied_captures.discard(task['installation'] + '.' + task['capture'])
            session = self.live
            if not session:
                return
            now = self.clock()
            if session['state'] == 'finalizing' and now - session['stopping'] >= FINALIZE_GRACE:
                self._fence(session, 'camera_finalize_timeout')
            try:
                if session['state'] not in ('stopping', 'finalizing', 'uncertain'):
                    self.authority.recheck(session['binding'], session['kind'])
                    if session['state'] == 'capture' and now >= session['acquire_end'] and session['lease_end'] >= session['acquire_end']:
                        self._fence(session, 'capture_deadline', finalize=True)
                    elif session['state'] == 'preview' and now >= session['preview_end']:
                        self._fence(session, 'preview_deadline')
                    else:
                        self._positive(session)
            except CameraError:
                self._fence(session, 'lease_or_authority_expired')
            if session['state'] == 'starting' and session['prep'] is not None and session['prep'].done():
                try:
                    session['prep'].result()
                    self._positive(session)
                    need(self.cgroup_members() == {os.getpid()}, 'camera_uncertain')
                    session['worker'] = self.worker_factory(session['kind'])
                    session['started'] = now
                    session['accepting'] = True
                    session['capture_id'] = secrets.token_hex(16)
                    session['state'] = session['kind']
                    if session['kind'] == 'capture':
                        session['acquire_end'] = now + session['seconds']
                except BaseException:
                    self._fence(session, 'camera_start_failed')
            worker = session['worker']
            if session['state'] in ('preview', 'capture'):
                if session['kind'] == 'preview' and now >= session['preview_end']:
                    self._fence(session, 'preview_deadline')
                elif session['kind'] == 'capture' and now >= session['acquire_end']:
                    self._fence(session, 'capture_deadline', finalize=True)
                elif now - (session['last_source'] if session['last_source'] is not None else session['started']) > SOURCE_STALL:
                    self._fence(session, 'camera_source_stalled')
                elif session['kind'] == 'capture' and not session['capture_ready'] and now - session['started'] > READY_WAIT:
                    self._fence(session, 'capture_not_ready')
            try:
                if worker:
                    for header, payload in worker.events():
                        if session['accepting'] or header.get('t') == 'eos':
                            self._event(session, header, payload)
                    if worker.eof and session['state'] in ('preview', 'capture'):
                        self._fence(session, 'camera_worker_ended')
                for name, future in list(session['jobs']):
                    if future.done():
                        session['jobs'].remove((name, future))
                        future.result()
                        if name == 'packet' and session['accepting']:
                            session['capture_ready'] = True
            except BaseException:
                self._fence(session, 'camera_worker_failed')
            if session['state'] in ('stopping', 'finalizing', 'uncertain'):
                if worker and worker.poll() is None:
                    if not session['term_sent']:
                        worker.signal(signal.SIGUSR1 if session['state'] == 'finalizing' else signal.SIGTERM)
                        session['term_sent'] = True
                    grace = FINALIZE_GRACE if session['state'] == 'finalizing' else 2.0
                    if now - session['stopping'] >= grace and not session['kill_sent']:
                        worker.signal(signal.SIGKILL)
                        session['kill_sent'] = True
                        session['discard'] = True
                    if now - session['stopping'] >= grace + 1:
                        session['state'] = 'uncertain'
                    return
                if worker and not worker.eof:
                    if now - session['stopping'] >= FINALIZE_GRACE:
                        worker.signal(signal.SIGKILL)
                        session['state'], session['discard'] = 'uncertain', True
                    return
                if session['prep'] is not None and not session['prep'].done() or session['jobs']:
                    return
                if worker:
                    if self.cgroup_members() - {os.getpid(), worker.pid}:
                        worker.signal(signal.SIGKILL)
                        session['state'], session['discard'] = 'uncertain', True
                        return
                    code = worker.poll()
                    session['discard'] |= code != 0 or session['kill_sent'] or (session['kind'] == 'capture' and not session['eos'])
                    worker.close()
                    session['worker'] = None
                if 'dispose' not in session:
                    try:
                        session['dispose'] = self.lane.submit(lambda: self._dispose(session,
                            not session['discard'] and session['kind'] == 'capture' and session['capture_ready']))
                    except CameraError:
                        pass
                    return
                if not session['dispose'].done():
                    return
                try:
                    capture = session['dispose'].result()
                except BaseException:
                    session['state'] = 'uncertain'
                    return
                if capture and session['cancel'].is_set():
                    def erase_late():
                        self.catalog.erase(capture['installation'], capture['id'])
                        return None
                    try:
                        session['dispose'] = self.lane.submit(erase_late)
                    except CameraError:
                        session['state'] = 'uncertain'
                    return
                if session['transition'] and session['reason'] == 'transition':
                    transition = session['transition']
                    session.update(kind='capture', action=transition['action'], seconds=transition['seconds'],
                                   lease_end=transition['lease_end'], state='allocated', cancel=threading.Event(),
                                   recorder=None, poster=None, prep=None, jobs=[], discard=False, term_sent=False,
                                   kill_sent=False, accepting=False, capture_ready=False, last_source=None,
                                   source_seq=0, source_pts=None, jpeg=None, jpeg_seq=0, jpeg_pts=None, reason=None, eos=False)
                    del session['dispose']
                    try:
                        self.start(session['id'])
                    except CameraError:
                        self._fence(session, 'transition_failed')
                    return
                self.terminal = {'session': session['id'], 'state': 'terminal', 'reason': session['reason'],
                                 'capture': capture, 'audit_failed': bool(self.audit.failed)}
                self.history[session['id']] = self.terminal
                while len(self.history) > 32:
                    self.history.popitem(last=False)
                self.live = None
                self._try_audit({'event': 'camera.stopped', 'installation': session['binding']['installation'],
                                 'session': session['id'], 'reason': session['reason'], 'published': bool(capture)})

    def session_status(self, session):
        return {'session': session['id'], 'state': session['state'], 'kind': session['kind'],
                'lease_remaining': max(0, session['lease_end'] - self.clock()),
                'capture_ready': session['capture_ready'] and session['state'] == 'capture' and session['accepting'],
                'reason': session['reason']}

    def status(self):
        with self.lock:
            return {'broker_instance': self.instance, 'qualified': self.qualified,
                    'state': self.live['state'] if self.live else 'idle',
                    'session': self.session_status(self.live) if self.live else None,
                    'last': copy.deepcopy(self.terminal), 'audit_failed': bool(self.audit.failed),
                    'storage_cleanup_pending': bool(self.catalog.cleanup_debt),
                    'cleanup_pending': len(self.cleanup),
                    'cleanup_uncertain': any(t['future'] is not None and t['future'].done() and t['future'].exception() is not None for t in self.cleanup)}

    def close(self):
        with self.lock:
            self.closed = True
            self.authority.value = None
            self.actions.clear()
            if self.live:
                self._fence(self.live, 'broker_stopped')
                if self.live['worker']:
                    self.live['worker'].signal(signal.SIGTERM)
        self.lane.close()
        if hasattr(self.audit, 'close'):
            self.audit.close()

    def handle(self, request, payload=b''):
        self.tick()
        need(not payload, 'camera_request_payload')
        op = request.get('op')
        need(type(op) is str, 'camera_fields_invalid')
        common = {'op', 'broker_instance'}
        if op == 'status':
            if set(request) == {'op'}:
                return self.status(), b''
            exact(request, common | {'session'})
            self._instance(request['broker_instance'])
            with self.lock:
                ident(request['session'])
                result = self.session_status(self.live) if self.live and self.live['id'] == request['session'] else self.history.get(request['session'])
                need(result is not None, 'camera_session_gone')
                return {'broker_instance': self.instance, 'session': copy.deepcopy(result)}, b''
        self._instance(request.get('broker_instance'))
        if op == 'authority.replace':
            exact(request, common | {'snapshot'})
            self.snapshot(request['snapshot'])
            return self.status(), b''
        if op == 'prepare':
            exact(request, common | {'action_id', 'kind', 'installation', 'owner_session_id', 'owner_epoch', 'seconds', 'expires_ns'})
            result = self.prepare(request['action_id'], request['kind'], request['installation'], request['owner_session_id'], request['owner_epoch'], request['seconds'], request['expires_ns'])
        elif op == 'open':
            exact(request, common | {'action_id', 'lease_s'})
            result = self.open(request['action_id'], request['lease_s'])
        elif op in ('start', 'stop', 'abort'):
            exact(request, common | {'session'})
            result = self.start(request['session']) if op == 'start' else self.stop(request['session']) if op == 'stop' else self.abort(request['session'])
        elif op == 'renew':
            exact(request, common | {'session', 'lease_s'})
            result = self.renew(request['session'], request['lease_s'])
        elif op == 'transition':
            exact(request, common | {'session', 'action_id', 'seconds'})
            result = self.transition(request['session'], request['action_id'], request['seconds'])
        elif op == 'preview.read':
            exact(request, common | {'session', 'owner_session_id', 'owner_epoch', 'after'})
            return self.frame(request['session'], request['owner_session_id'], request['owner_epoch'], request['after'])
        elif op in ('list', 'pin.open', 'read'):
            fields = {'installation', 'owner_session_id', 'owner_epoch'}
            fields |= {'capture_id', 'asset', 'request_id', 'request_expires_ns'} if op == 'pin.open' else {'pin', 'offset', 'length'} if op == 'read' else set()
            if op == 'list' and 'before' in request:
                fields |= {'before'}
            exact(request, common | fields)
            with self.lock:
                self._allow_installation(request['installation'])
                binding, _ = self.authority.binding(request['installation'], request['owner_session_id'], request['owner_epoch'], acquisition=False)
                self.authority.recheck(binding, delivery=True)
            owner = (request['owner_session_id'], request['owner_epoch'])
            if op == 'list':
                before = integer(request.get('before', 0))
                rows = [r for r in self.catalog.list(request['installation'])
                        if (before == 0 or r['seq'] < before)
                        and (r['digest'], r['grant_revision']) == (binding['digest'], binding['grant_revision'])
                        and not self._capture_pending(r['installation'], r['id'])
                        and r['installation'] + '.' + r['id'] not in self.denied_captures]
                result = {'captures': rows[:8], 'next_before': rows[7]['seq'] if len(rows) > 8 else None}
            elif op == 'pin.open':
                ident(request['capture_id'])
                need(request['installation'] + '.' + request['capture_id'] not in self.denied_captures, 'capture_not_found')
                need(not self._capture_pending(request['installation'], request['capture_id']), 'capture_not_ready')
                token = ident(request['request_id'])
                expires = integer(request['request_expires_ns'], 1, 2 ** 63 - 1)
                now_ns = int(self.clock() * 1e9)
                need(now_ns < expires <= now_ns + int(storage.PIN_IDLE * 1e9), 'pin_request_expired')
                canonical = (binding, request['capture_id'], request['asset'], expires)
                with self.lock:
                    self.pin_requests = {k: v for k, v in self.pin_requests.items() if now_ns < v['expiry']}
                    prior = self.pin_requests.get(token)
                    if prior:
                        need(prior['canonical'] == canonical, 'pin_request_conflict')
                        need(prior['result'] is not None, 'pin_busy')
                        with self.catalog.pin_lock:
                            existing = self.catalog.pins.get(prior['result']['pin'])
                            need(existing is not None and not existing['closed'] and not existing['denied']
                                 and self.clock() < existing['expiry'], 'pin_expired')
                        return dict(prior['result']), b''  # no pin TTL refresh on a duplicate open
                    need(len(self.pin_requests) < 32, 'pin_busy')
                    record = {'canonical': canonical, 'expiry': expires, 'result': None}
                    self.pin_requests[token] = record
                try:
                    result = self.catalog.pin_open(request['installation'], request['capture_id'], owner, request['asset'])
                except BaseException:
                    with self.lock:
                        # Failure is remembered for this request id; retry needs a fresh owner request.
                        record['result'] = {'pin': None}
                    raise
            else:
                ident(request['pin'])
                with self.catalog.pin_lock:
                    pin = self.catalog.pins.get(request['pin'])
                    need(pin is not None and pin['installation'] == request['installation']
                         and pin['key'] not in self.denied_captures and pin.get('authority') == binding, 'pin_expired')
                data = self.catalog.read(request['pin'], owner, request['offset'], request['length'])
                with self.lock:
                    self._allow_installation(request['installation'])
                    need(pin['key'] not in self.denied_captures, 'pin_expired')
                    self.authority.recheck(binding, delivery=True)
                return {'offset': request['offset'], 'bytes': len(data)}, data
            with self.lock:
                try:
                    self._allow_installation(request['installation'])
                    self.authority.recheck(binding, delivery=True)
                    if op == 'pin.open':
                        need(not self._capture_pending(request['installation'], request['capture_id']), 'capture_not_ready')
                        with self.catalog.pin_lock:
                            pin = self.catalog.pins.get(result['pin'])
                            need(pin is not None and not pin['closed'] and not pin['denied'], 'pin_expired')
                            need((pin['digest'], pin['grant_revision']) == (binding['digest'], binding['grant_revision']), 'capture_grant_stale')
                            pin['authority'] = binding
                            record['result'] = dict(result)
                except CameraError:
                    if op == 'pin.open':
                        self.catalog.pin_close(result['pin'])
                    raise
        elif op == 'pin.close':
            exact(request, common | {'pin'})
            self.catalog.pin_close(request['pin'])
            result = {'closed': True}
        elif op in ('erase', 'revoke'):
            fields = {'installation', 'capture_id'} if op == 'erase' else {'installation'}
            exact(request, common | fields)
            ident(request['installation'])
            with self.lock:
                if (self.live and self.live['binding']['installation'] == request['installation']
                        and (op == 'revoke' or self.live.get('capture_id') == request.get('capture_id'))):
                    self._fence(self.live, 'revoked')
                self.actions = {k: v for k, v in self.actions.items() if v['binding']['installation'] != request['installation']}
                if op == 'revoke':
                    self.revoked[request['installation']] = self.authority.grant_floors.get(request['installation'], 0)
                    self.denied_installations.add(request['installation'])
                else:
                    ident(request['capture_id'])
                    self.denied_captures.add(request['installation'] + '.' + request['capture_id'])
                self._cleanup_task(request['installation'], request.get('capture_id'))
            result = {'cleanup_pending': True}
        else:
            raise CameraError('camera_operation_invalid')
        return result, b''
