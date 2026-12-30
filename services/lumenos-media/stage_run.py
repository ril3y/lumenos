"""One native video/audio pair. No consent or owner authority is inferred here.

Only Manager may construct a pair after a platform StagePermit. The production
manager has no permit provider until native ownership and paint-epoch integration
lands. All child communication is nonblocking and bounded.
"""
import fcntl
import ctypes
import errno
import hashlib
import json
import math
import os
import re
import signal
import stat
import subprocess
import time

LINE_MAX = 512
BUFFER_MAX = 4096
FINAL_RECORDS_MAX = 1024  # 60 s at <=16/s plus the bounded burst and terminal records
FINAL_BYTES_MAX = FINAL_RECORDS_MAX * LINE_MAX
STDERR_MAX = 32768
VIDEO_MAX = 64 * 1024 * 1024
AUDIO_MAX = 16 * 1024 * 1024
OVERLAY_BYTES = 1080 * 1920 * 4
ATLAS_BYTES = 3 * 1080 * 84 * 4
SAFE_INT = 2 ** 53 - 1
INT64 = 2 ** 63 - 1
SEALS = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
KINDS = ('none', 'mic-listening', 'mic-recording')
REASONS = ('eos', 'stop', 'deadline', 'protocol', 'presentation', 'decode', 'gpu', 'io')
BINDING = ('run', 'instance', 'own_epoch')
_LIBC = ctypes.CDLL(None, use_errno=True)
_LIBC.prctl.argtypes = (ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong)
_LIBC.prctl.restype = ctypes.c_int


def parent_death(parent_pid):
    """The media manager is single-threaded. Arm before exec, with the fork/death race closed.

    Video EOF is also terminal, but an ALSA sibling must stop on manager death even
    if it never reads stdin. This needs no capability and is not a cleanup proof.
    """
    def setup():
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        if _LIBC.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
            os._exit(126)
        if os.getppid() != parent_pid:
            os.kill(os.getpid(), signal.SIGTERM)
            os._exit(126)
    return setup


def spawn_boundary(executable):
    # The daemon is one selector loop and starts no threads. Refuse if a later
    # integration changes that architecture: Python preexec is unsafe with threads.
    need(len(os.listdir('/proc/self/task')) == 1, 'stage spawn requires a single-threaded manager')
    info = os.lstat(executable)
    need(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o6000,
         'stage executable may not change credentials')
    try:
        capabilities = os.getxattr(executable, 'security.capability', follow_symlinks=False)
    except OSError as exc:
        if exc.errno not in (errno.ENODATA, errno.ENOTSUP):
            raise
    else:
        need(not capabilities, 'stage executable may not have file capabilities')


class StageError(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise StageError(message)


def exact(value, fields):
    need(type(value) is dict and set(value) == set(fields), 'stage schema invalid')


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def unique(pairs):
    value = {}
    for key, item in pairs:
        need(key not in value, 'stage duplicate field')
        value[key] = item
    return value


def sealed(raw, name='lumenos-stage-config'):
    raw = bytes(raw)  # immutable expectation; never compare against a mutable caller buffer
    fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        view = memoryview(raw)
        while view:
            n = os.write(fd, view)
            need(n > 0, 'stage short write')
            view = view[n:]
        seal_verify(fd, hashlib.sha256(raw).hexdigest(), len(raw))
        need(os.pread(fd, len(raw) + 1, 0) == raw, 'sealed bytes differ from the original input')
        return fd
    except BaseException:
        os.close(fd)
        raise


def seal_verify(fd, expected_sha256, expected_bytes):
    """Seal first, then verify the exact immutable bytes the child will receive.

    Hashing chunks on their way into a writable memfd is insufficient: an alias
    may still rewrite an earlier chunk. Permission changes alone do not revoke
    an already open writable fd. The post-seal hash is the commitment check.
    """
    os.fchmod(fd, 0o400)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, SEALS)
    check_fd(fd, expected_bytes, expected_bytes)
    sha, offset = hashlib.sha256(), 0
    while offset < expected_bytes:
        chunk = os.pread(fd, min(1024 * 1024, expected_bytes - offset), offset)
        need(bool(chunk), 'sealed stage input shortened')
        sha.update(chunk)
        offset += len(chunk)
    need(sha.hexdigest() == expected_sha256, 'sealed stage input differs from commitment')
    os.lseek(fd, 0, os.SEEK_SET)


def check_fd(fd, low, high):
    need(type(fd) is int and fd >= 3, 'stage fd invalid')
    info = os.fstat(fd)
    need(stat.S_ISREG(info.st_mode) and low <= info.st_size <= high, 'stage input size invalid')
    need(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & SEALS == SEALS, 'stage input is not sealed')


def validate_config(config, now_ns):
    exact(config, ('v', 'run', 'instance', 'boot', 'control_generation', 'own_epoch', 'ind_seq',
                   'state', 'first_frame_deadline_ns', 'deadline_ns'))
    need(type(config['v']) is int and config['v'] == 1, 'stage version invalid')
    for key, pattern in [('run', r'app-[0-9a-f]{32}'), ('instance', r'[0-9a-f]{16}'),
                         ('control_generation', r'[0-9a-f]{32}'), ('own_epoch', r'[0-9a-f]{32}'),
                         ('boot', r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')]:
        need(type(config[key]) is str and re.fullmatch(pattern, config[key]), 'stage binding invalid')
    need(integer(config['ind_seq'], 0, SAFE_INT) and config['state'] in KINDS, 'stage initial tag invalid')
    need(integer(config['first_frame_deadline_ns'], 1, INT64)
         and integer(config['deadline_ns'], 1, INT64), 'stage deadline invalid')
    need(now_ns < config['first_frame_deadline_ns'] <= min(config['deadline_ns'], now_ns + 2_000_000_000)
         and config['deadline_ns'] <= now_ns + 60_000_000_000, 'stage deadline invalid')
    return dict(config)


class StagePermit:
    """Local provider result, not authentication of a separate process.

    The production provider must implement the credentialled root-helper/control
    boundary before constructing this. This class alone grants no IPC authority.
    """
    def __init__(self, config):
        self.config = dict(config)


class RestorationProof:
    """Fresh platform paint proof, delivered only by the eventual trusted provider."""
    def __init__(self, config, paint_epoch, pts_ns):
        self.binding = {k: config[k] for k in ('run', 'instance', 'boot', 'control_generation', 'own_epoch')}
        self.paint_epoch, self.pts_ns = paint_epoch, pts_ns


class Pair:
    def __init__(self, config, inputs, lease_s, *, player, aplay, clock_ns=time.monotonic_ns,
                 spawn_video=None, spawn_audio=None, stop_grace=10):
        self.clock_ns = clock_ns
        self.config = validate_config(config, clock_ns())
        need(type(inputs) is dict and set(inputs) <= {'video', 'audio', 'atlas', 'overlay'}
             and {'video', 'atlas'} <= set(inputs), 'stage inputs invalid')
        need(len(set(inputs.values())) == len(inputs), 'stage duplicate input fd')
        check_fd(inputs['video'], 1, VIDEO_MAX)
        check_fd(inputs['atlas'], ATLAS_BYTES, ATLAS_BYTES)
        if 'audio' in inputs:
            check_fd(inputs['audio'], 1, AUDIO_MAX)
        if 'overlay' in inputs:
            check_fd(inputs['overlay'], OVERLAY_BYTES, OVERLAY_BYTES)
        need(type(lease_s) in (int, float) and math.isfinite(lease_s) and 0.5 <= lease_s <= 5,
             'stage lease invalid')
        self.inputs = dict(inputs)
        self.config_fd = sealed(json.dumps(self.config, separators=(',', ':')).encode())
        self.video = self.audio = None
        self.player, self.aplay = player, aplay
        self.spawn_video = spawn_video or self._spawn_video
        self.spawn_audio = spawn_audio or self._spawn_audio
        self.lease_end = min(self.config['deadline_ns'], clock_ns() + int(lease_s * 1e9))
        self.stop_grace_ns = int(stop_grace * 1e9)
        self.phase = 'starting'
        self.reason = self.error = None
        self.stopping_at = None
        self.killed = False
        self.last_presented = None
        self.exit_record = self.retired_record = None
        self.output = bytearray()
        self.stderr = bytearray()
        self.stdout_eof = False
        self.accepted_tags = {config['ind_seq']: config['state']}
        self.current_seq, self.current_kind = config['ind_seq'], config['state']
        self.has_overlay_command = False
        self.progress_tokens, self.progress_at = 16.0, clock_ns()
        self.overlay_tokens, self.overlay_at = 8.0, clock_ns()
        self.closed = False
        self.audio_started = False
        self.video_code = self.audio_code = None
        self.records = 0

    def _spawn_video(self):
        spawn_boundary(self.player)
        argv = [self.player, '--stage-v1', '--config-fd', str(self.config_fd),
                '--video-fd', str(self.inputs['video']), '--atlas-fd', str(self.inputs['atlas'])]
        if 'overlay' in self.inputs:
            argv += ['--overlay-fd', str(self.inputs['overlay'])]
        return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                close_fds=True, pass_fds=tuple(self.inputs[k] for k in ('video', 'atlas', 'overlay') if k in self.inputs) + (self.config_fd,),
                                preexec_fn=parent_death(os.getpid()),
                                env={'PATH': '/usr/bin:/bin', 'LANG': 'C', 'LC_ALL': 'C',
                                     'XDG_RUNTIME_DIR': '/run/user/1000', 'WAYLAND_DISPLAY': 'wayland-lumenos'})

    def _spawn_audio(self):
        spawn_boundary(self.aplay)
        fd = self.inputs['audio']
        return subprocess.Popen([self.aplay, '-q', '--', '-'],
                                stdin=fd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                close_fds=True, pass_fds=(),
                                preexec_fn=parent_death(os.getpid()),
                                env={'PATH': '/usr/bin:/bin', 'LANG': 'C', 'LC_ALL': 'C'})

    @staticmethod
    def nonblocking(proc):
        for name in ('stdin', 'stdout', 'stderr'):
            pipe = getattr(proc, name, None)
            if pipe is not None:
                os.set_blocking(pipe.fileno(), False)

    def start(self):
        need(self.video is None and self.phase == 'starting', 'stage already started')
        try:
            need(self.clock_ns() < min(self.lease_end, self.config['first_frame_deadline_ns'], self.config['deadline_ns']),
                 'stage startup already expired')
            self.video = self.spawn_video()
            self.nonblocking(self.video)
        except BaseException:
            # A spawn returning a child before setup fails must still be owned and stopped.
            if self.video is None:
                self.close_inputs()
            else:
                self.stop('io')
            raise

    def binding(self):
        return {k: self.config[k] for k in BINDING}

    def matches(self, request, instance):
        return request == self.config['run'] and instance == self.config['instance']

    def _write(self, command):
        raw = (json.dumps(command, separators=(',', ':')) + '\n').encode('ascii')
        need(len(raw) <= LINE_MAX and self.video is not None and self.video.stdin is not None,
             'stage command unavailable')
        try:
            need(os.write(self.video.stdin.fileno(), raw) == len(raw), 'stage short command write')
        except (OSError, StageError):
            self.stop('io')
            raise StageError('stage command failed') from None

    def overlay(self, seq, kind):
        need(self.phase in ('starting', 'native'), 'stage not current')
        need(integer(seq, 0, SAFE_INT) and kind in KINDS, 'stage overlay invalid')
        if self.has_overlay_command and seq == self.current_seq and kind == self.current_kind:
            return {'updated': False}
        if seq <= self.current_seq:
            if seq == self.current_seq and kind != self.current_kind:
                self.stop('protocol')
            raise StageError('stage overlay sequence invalid')
        now = self.clock_ns()
        if now >= min(self.lease_end, self.config['deadline_ns']):
            self.stop('deadline')
            raise StageError('stage overlay after expiry')
        self.overlay_tokens = min(8., self.overlay_tokens + (now - self.overlay_at) / 1e9 * 8)
        self.overlay_at = now
        if self.overlay_tokens < 1:
            self.stop('protocol')
            raise StageError('stage overlay rate exceeded')
        self.overlay_tokens -= 1
        self._write({'t': 'overlay', **self.binding(), 'ind_seq': seq, 'state': kind})
        self.current_seq, self.current_kind, self.has_overlay_command = seq, kind, True
        self.accepted_tags[seq] = kind
        # At most two hardware buffers can be in flight, but retain a bounded command history.
        if len(self.accepted_tags) > 64:
            self.accepted_tags.pop(next(iter(self.accepted_tags)))
        return {'updated': True}

    def renew(self, lease_s):
        now = self.clock_ns()
        need(type(lease_s) in (int, float) and math.isfinite(lease_s) and 0.5 <= lease_s <= 5,
             'stage lease invalid')
        if self.phase == 'starting':
            raise StageError('stage has not presented')
        if self.phase != 'native' or now >= min(self.lease_end, self.config['deadline_ns']):
            self.stop('deadline')
            raise StageError('stage lease lapsed or not presented')
        if not self.fresh(now):
            if not self.timely(now):
                self.stop('presentation')
                raise StageError('stage presentation stale')
            # An older queued buffer is correctly tagged. It is not current-kind
            # proof, but allow the next buffer to show the new tag within the
            # existing lease/deadline; never extend either while waiting.
            raise StageError('stage overlay not presented')
        self.lease_end = min(self.config['deadline_ns'], now + int(lease_s * 1e9))
        return {'renewed': True}

    def fresh(self, now=None):
        now = self.clock_ns() if now is None else now
        p = self.last_presented
        return (self.timely(now)
                and p['ind_seq'] == self.current_seq and p['state'] == self.current_kind)

    def timely(self, now=None):
        now = self.clock_ns() if now is None else now
        return self.last_presented is not None and 0 <= now - self.last_presented['pts_ns'] < 1_000_000_000

    def stop(self, reason='stop', video_ended=False):
        if self.stopping_at is not None:
            return
        self.stopping_at, self.phase = self.clock_ns(), 'retiring'
        self.reason = self.reason or reason
        # Never wait on the command pipe: SIGTERM is an independent stop path.
        if not video_ended and self.video is not None and self.video.poll() is None:
            try:
                self._write_stop()
            finally:
                self._signal(self.video, signal.SIGTERM)
        if self.audio is not None and self.audio.poll() is None:
            self._signal(self.audio, signal.SIGTERM)

    def _write_stop(self):
        if self.video.stdin is not None:
            raw = (json.dumps({'t': 'stop', **self.binding()}, separators=(',', ':')) + '\n').encode()
            try:
                os.write(self.video.stdin.fileno(), raw)
            except OSError:
                pass

    @staticmethod
    def _signal(proc, sig):
        try:
            proc.send_signal(sig)
        except ProcessLookupError:
            pass

    def _record(self, raw):
        self.records += 1
        need(len(raw) + 1 <= LINE_MAX and b'\0' not in raw, 'stage record too large')
        try:
            record = json.loads(raw.decode('ascii'), object_pairs_hook=unique,
                                parse_constant=lambda _: (_ for _ in ()).throw(StageError('stage number invalid')))
        except (UnicodeError, ValueError) as exc:
            raise StageError('stage record malformed') from exc
        need(type(record) is dict, 'stage record invalid')
        for k, value in self.binding().items():
            need(record.get(k) == value, 'stage record binding invalid')
        typ = record.get('t')
        if typ == 'progress':
            exact(record, ('t', *BINDING, 'pseq', 'pts_ns', 'presented', 'ind_seq', 'state'))
            need(self.exit_record is None and self.retired_record is None, 'stage progress after exit')
            for k in ('pseq', 'presented'):
                need(integer(record[k], 1, SAFE_INT), 'stage counter invalid')
                need(self.last_presented is None or record[k] > self.last_presented[k], 'stage counter repeated')
            now = self.clock_ns()
            need(integer(record['pts_ns'], 1, INT64) and record['pts_ns'] <= now,
                 'stage presentation clock invalid')
            need(self.last_presented is None or record['pts_ns'] > self.last_presented['pts_ns'],
                 'stage presentation time repeated')
            need(integer(record['ind_seq'], 0, SAFE_INT)
                 and self.accepted_tags.get(record['ind_seq']) == record['state'], 'stage tag unknown')
            need(record['pts_ns'] >= self.progress_at, 'stage presentation predates the run')
            # Account for the proved presentation clock, not the burst at which a
            # stalled manager reads its pipe. Old queued records stay stale for
            # custody, but valid buffered output must not lose cleanup evidence.
            self.progress_tokens = min(16., self.progress_tokens + (record['pts_ns'] - self.progress_at) / 1e9 * 16)
            self.progress_at = record['pts_ns']
            need(self.progress_tokens >= 1, 'stage progress rate exceeded')
            self.progress_tokens -= 1
            self.last_presented = record
            if self.phase == 'starting' and self.fresh(now):
                need(now < min(self.lease_end, self.config['deadline_ns'], self.config['first_frame_deadline_ns']),
                     'stage first frame too late')
                if 'audio' in self.inputs and self.video.poll() is not None:
                    self.reason = 'stage_video_ended_before_audio'
                elif 'audio' in self.inputs:
                    try:
                        self.audio = self.spawn_audio()
                        self.nonblocking(self.audio)
                        self.audio_started = True
                    except (OSError, subprocess.SubprocessError, StageError):
                        self.reason = 'stage_audio_failed'
                        self.stop('io')
                        return
                    except BaseException:
                        self.reason = 'stage_audio_failed'
                        self.stop('io')
                        raise
                self.phase = 'native'
        elif typ == 'exit':
            exact(record, ('t', *BINDING, 'reason', 'error', 'presented'))
            need(self.exit_record is None and self.retired_record is None, 'stage duplicate exit')
            need(record['reason'] in REASONS and integer(record['error'], -4095, 0)
                 and integer(record['presented'], 0, SAFE_INT), 'stage exit invalid')
            need(self.last_presented is None or record['presented'] >= self.last_presented['presented'],
                 'stage exit counter went backwards')
            self.exit_record = record
            self.stop(record['reason'], video_ended=True)
        elif typ == 'retired':
            exact(record, ('t', *BINDING, 'software_restored'))
            need(self.exit_record is not None and self.retired_record is None
                 and record['software_restored'] is True, 'stage retirement invalid')
            self.retired_record = record
        else:
            raise StageError('stage record type invalid')

    def feed(self, raw):
        self.output.extend(raw)
        need(len(self.output) <= BUFFER_MAX, 'stage output buffer overflow')
        while b'\n' in self.output:
            line, _, rest = self.output.partition(b'\n')
            self.output = bytearray(rest)
            self._record(line)
        need(len(self.output) < LINE_MAX, 'stage partial record too large')

    def drain(self, final=False):
        if self.video is None or self.closed:
            return
        try:
            total, records_before = 0, self.records
            budget = FINAL_BYTES_MAX if final else BUFFER_MAX
            while not self.stdout_eof and total < budget:
                try:
                    data = os.read(self.video.stdout.fileno(), min(budget - total, BUFFER_MAX - len(self.output)))
                except BlockingIOError:
                    break
                if not data:
                    self.stdout_eof = True
                    need(not self.output and self.retired_record is not None, 'stage output ended before retirement')
                    break
                total += len(data)
                self.feed(data)
                need(self.records - records_before <= FINAL_RECORDS_MAX, 'stage final record budget exceeded')
            if final:
                need(self.stdout_eof, 'stage final output exceeds bounded drain')
        except (OSError, StageError, ValueError):
            self.error = 'stage_protocol_failed'
            self.stop('protocol')
        for child in (self.video, self.audio):
            pipe = getattr(child, 'stderr', None)
            if pipe is not None:
                try:
                    data = os.read(pipe.fileno(), BUFFER_MAX)
                    self.stderr.extend(data[:max(0, STDERR_MAX - len(self.stderr))])
                except (BlockingIOError, OSError):
                    pass

    def poll(self):
        if self.phase in ('restoring', 'quarantined', 'retired'):
            return False
        self.drain(final=self.video is not None and self.video.poll() is not None)
        now = self.clock_ns()
        if self.stopping_at is None:
            if now >= min(self.lease_end, self.config['deadline_ns']):
                self.stop('deadline')
            elif self.phase == 'starting' and now >= self.config['first_frame_deadline_ns']:
                self.stop('presentation')
            elif self.phase == 'native' and not self.timely(now):
                self.stop('presentation')
        if self.video is not None:
            self.video_code = self.video.poll()
            if self.video_code is not None and self.stopping_at is None:
                self.stop(self.exit_record['reason'] if self.exit_record else 'io')
        if self.audio is not None:
            self.audio_code = self.audio.poll()
            if self.audio_code is not None and self.audio_code != 0 and self.stopping_at is None:
                self.reason = 'stage_audio_failed'
                self.stop('io')
        if self.stopping_at is not None and now - self.stopping_at >= self.stop_grace_ns:
            # Native forced kill is never proof of clean resources. Manager quarantines below.
            for child in (self.video, self.audio):
                if child is not None and child.poll() is None:
                    self.killed = True
                    child.kill()
        gone = self.video is not None and self.video.poll() is not None and (self.audio is None or self.audio.poll() is not None)
        if gone:
            self.drain(final=True)
            self.close_inputs()
            for child in (self.video, self.audio):
                for name in ('stdin', 'stdout', 'stderr'):
                    pipe = getattr(child, name, None)
                    if pipe is not None:
                        pipe.close()
            self.phase = 'restoring' if self.native_retired() else 'quarantined'
            return True
        return False

    def native_retired(self):
        return (self.closed and self.video_code in (0, 1) and self.retired_record is not None
                and self.exit_record is not None and not self.killed and self.error is None)

    def close_inputs(self):
        if self.closed:
            return
        for fd in [self.config_fd, *self.inputs.values()]:
            os.close(fd)
        self.closed = True

    def restored(self, proof):
        now = self.clock_ns()
        need(self.phase == 'restoring' and self.native_retired() and isinstance(proof, RestorationProof),
             'stage restoration unproven')
        need(type(proof.binding) is dict
             and set(proof.binding) == {'run', 'instance', 'boot', 'control_generation', 'own_epoch'},
             'stage restoration binding invalid')
        need(proof.binding == {k: self.config[k] for k in proof.binding},
             'stage restoration binding invalid')
        need(type(proof.paint_epoch) is str and re.fullmatch('[0-9a-f]{32}', proof.paint_epoch)
             and integer(proof.pts_ns, 1, INT64) and 0 <= now - proof.pts_ns < 500_000_000,
             'stage restoration stale')
        self.phase = 'retired'

    def status(self):
        receipt = None if self.last_presented is None else {
            k: self.last_presented[k] for k in ('run', 'instance', 'own_epoch', 'pseq', 'pts_ns', 'ind_seq', 'state')}
        binding = {k: self.config[k] for k in ('boot', 'control_generation', 'own_epoch', 'run', 'instance')}
        facts = {'video_reaped': self.video is not None and self.video_code is not None,
                 'audio_reaped': self.audio is None or self.audio_code is not None,
                 'inputs_closed': self.closed, 'exit_record': self.exit_record is not None,
                 'retired_record': self.retired_record is not None, 'forced_kill': self.killed,
                 'protocol_failed': self.error is not None}
        return {'phase': self.phase, 'binding': binding, 'retirement': facts, 'last_presented': receipt,
                'presented': 0 if self.last_presented is None else self.last_presented['presented'],
                'native_retired': self.native_retired(), 'audio_started': self.audio_started,
                'reason': self.reason, 'error': self.error, 'video_exit': self.video_code,
                'audio_exit': self.audio_code, 'killed': self.killed}
