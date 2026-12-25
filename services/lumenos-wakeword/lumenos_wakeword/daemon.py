"""lumenos-wakeword: listen for "hey lumen", record the request, hand it to the voice bridge.

States: LISTEN (run the model on every 80 ms frame) -> RECORD (VAD-bounded request, model
paused) -> LISTEN (model state reset, refractory restarted). The bridge POST runs on one
worker thread with a one-slot queue, so capture never stalls and requests never pile up. A
wake word heard while a request is still being answered is ignored.

Voice modal (when control's indicator adapter is present, voice.py): wake -> listening (level)
-> thinking -> answered/error. The wake sound plays only after control confirmed the modal
visible; an unconfirmed wake drops the request (no sound, buffered audio zeroed, nothing sent).
Capture starts at detection (with pre-roll), so nothing said during the confirmation is lost.

Privacy: normal mode makes no intentional audio-file writes. Request audio lives in memory
until the POST finishes and is then zeroed (best effort: Python, socket and OS copies are not
guaranteed erased). Only collect mode writes clips, and it FAILS CLOSED: it needs a protected
'mic-recording' indicator lease from control's local adapter (INDICATOR-PROTOCOL.md) to
start, and every clip is dropped while that lease is not valid.
"""
import argparse
import json
import logging
import queue
import secrets
import signal
import socket
import sys
import threading
import time
from urllib.parse import urlsplit

import numpy as np

from . import config as config_mod
from .audio import CaptureStopped, ProcessCapture, scrub, wav_bytes
from .engine import FRAME, SAMPLE_RATE, Detector, WakeWordEngine
from .indicator import IndicatorClient, IndicatorUnavailable, Lease
from .net import BridgeClient, make_notifier
from .spool import Spool, SpoolError, SpoolFull
from .vad import Recorder, make_vad
from .voice import SoundError, VoiceChannel, WakeSound, level_of

log = logging.getLogger('lumenos-wakeword')
RING_S = 2.0
CLIP_PRE_S, CLIP_POST_S = 1.5, 0.5          # the handoff's "2 s clip around the trigger"
MAX_QUEUE_AGE_S = 5.0                       # an older queued request is dropped, never sent late
WAIT_OUTCOMES = ('not_understood', 'busy', 'error')   # the bridge's wait-mode statuses
WAKE_DECISION_S = 3.0                       # control answers voice wake within 2 s (socket deadline)
REARM_S = 3.0                               # wait between mic-listening lease attempts while not visible

TEXT = {
    'listening': 'Listening…',
    'no_speech': "Didn't catch that",
    'sent': 'Thinking…',
    'not_configured': 'Voice bridge not configured',
    'failed': 'Voice bridge unavailable',
    'refused': 'Voice bridge refused the request',
    'backoff': 'Voice bridge unavailable',
    'busy': 'Still sending the last request',
    'stale': 'Request dropped: it waited too long',
    'bridge_busy': 'Hermes is busy with another request',
    'bad_reply': 'Voice bridge sent a bad reply',
}
# Voice modal text for each outcome (None: the modal just closes; the answer is a card).
VOICE_TEXT = {
    'answered': None,
    'sent': None,
    'no_speech': "Didn't catch that",
    'not_understood': "Didn't catch that",
    'busy': 'Hermes is busy with another request',
    'bridge_busy': 'Hermes is busy with another request',
    'error': "Hermes didn't answer",
    'bad_reply': "Hermes didn't answer",
    'not_configured': TEXT['not_configured'],
    'failed': TEXT['failed'],
    'backoff': TEXT['backoff'],
    'refused': TEXT['refused'],
    'stale': TEXT['stale'],
}


class CollectRefused(RuntimeError):
    pass


class WakeWordService:
    def __init__(self, cfg, engine, notifier, bridge, *, spool=None, lease=None, threaded=True, voice=None):
        self.cfg = cfg
        self.voice = voice                  # VoiceChannel, or None (no indicator adapter: toasts only)
        self.session = None                 # the VoiceSession being recorded
        self.inflight = threading.Event()   # a request is being recorded or answered
        self.engine = engine
        self.detector = Detector(cfg['threshold'], cfg['refractory_s'])
        self.notifier = notifier
        self.bridge = bridge
        self.spool = spool if cfg['collect']['enabled'] else None
        self.lease = lease if self.spool is not None else None
        self.required_lease = None          # set when indicator.required_for_listening
        if self.spool is not None and self.lease is None:
            raise CollectRefused('collect mode needs a protected indicator lease')
        self.ring = np.zeros(int(RING_S * SAMPLE_RATE), dtype=np.int16)
        self.state = 'listen'
        self.recorder = None
        self.clip = None
        self.frames = 0
        self.events = []          # (kind, detail) for tests and the log
        self.threaded = threaded
        self.jobs = queue.Queue(maxsize=1)
        self.stopping = threading.Event()
        if threaded:
            self.worker = threading.Thread(target=self._work, name='bridge', daemon=True)
            self.worker.start()

    # -- audio path (capture thread) ------------------------------------------------
    def on_frame(self, frame):
        self.frames += 1
        self.ring = np.concatenate((self.ring[FRAME:], frame))
        if self.clip is not None:
            self._clip_frame(frame)
        if self.state == 'listen':
            score = self.engine.process(frame)
            if self.detector.update(score):
                if self.inflight.is_set():
                    self.events.append(('trigger_ignored', 'busy'))
                    log.info('wake word ignored: the last request is still being answered')
                else:
                    self._trigger(score)
        else:
            if self.session is not None and self.session.refused:
                self._abort('not_visible')
                return
            result = self.recorder.push(frame)
            if self.session is not None and result is None:
                self.voice.level(self.session, level_of(frame))
            if result is not None:
                self._finish(result)

    def _trigger(self, score):
        self.request_id = secrets.token_hex(8)
        self.score = score
        self.events.append(('trigger', round(score, 3)))
        log.info('wake word (score %.3f, request %s)', score, self.request_id)
        self.inflight.set()
        req = self.cfg['request']
        pre = int(req['preroll_ms'] * SAMPLE_RATE / 1000)
        preroll = self.ring[len(self.ring) - pre:] if pre else None
        # Capture starts here, at detection: the pre-roll plus everything after it.
        self.recorder = Recorder(make_vad(req), req, preroll=preroll, noise=self.ring)
        if self.voice is not None:
            ttl = req['start_timeout_s'] + req['max_s'] + 5
            self.session = self.voice.begin(self.request_id, self.recorder, ttl)
        else:
            self.notifier.toast(TEXT['listening'], ttl_s=self.cfg['notify']['listening_ttl_s'])
        if self.spool is not None and not self.lease.valid():
            self.events.append(('clip', 'refused_no_indicator'))
            log.error('collect: no valid protected indicator lease; trigger clip NOT saved')
        elif self.spool is not None:
            self.clip = {'audio': [self.ring[-int(CLIP_PRE_S * SAMPLE_RATE):].copy()],
                         'need': int(CLIP_POST_S * SAMPLE_RATE), 'score': score}
        self.state = 'record'

    def _clip_frame(self, frame):
        take = frame[:self.clip['need']]
        self.clip['audio'].append(take.copy())
        self.clip['need'] -= len(take)
        if self.clip['need'] <= 0:
            clip, self.clip = self.clip, None
            audio = np.concatenate(clip['audio'])
            if not self.lease.valid():
                self.events.append(('clip', 'refused_no_indicator'))
                log.error('collect: indicator lease lost before the clip was complete; not saved')
                scrub(audio, *clip['audio'])
                return
            try:
                path = self.spool.save('unreviewed', audio, 'trigger-%03d' % int(clip['score'] * 1000))
                self.events.append(('clip', path.name))
                log.info('collect: saved %s', path.name)
            except (SpoolFull, SpoolError, OSError) as exc:
                log.warning('collect: clip not saved: %s', exc)
            scrub(audio, *clip['audio'])

    def _back_to_listen(self, recorder):
        recorder.scrub()
        self.session = None
        self.engine.reset()
        self.detector.hold()
        self.state = 'listen'

    def _abort(self, reason):
        """The voice modal was not confirmed visible: drop the capture, send nothing, no sound."""
        recorder, self.recorder = self.recorder, None
        self.events.append(('request', reason))
        log.error('request %s dropped: voice modal not visible (fail closed)', self.request_id)
        self._back_to_listen(recorder)
        self.inflight.clear()

    def _finish(self, result):
        recorder, self.recorder = self.recorder, None
        session = self.session
        self.events.append(('request', result))
        if result == 'no_speech':
            log.info('no request heard after the wake word')
            if session is not None:
                self.voice.state(session, 'error', VOICE_TEXT['no_speech'])
            else:
                self.notifier.toast(TEXT['no_speech'], ttl_s=5)
            self.inflight.clear()
        else:
            audio = recorder.audio()
            wav = wav_bytes(audio)
            scrub(audio)
            log.info('request %s: %.1f s (%s)', self.request_id, len(audio) / SAMPLE_RATE, result)
            if session is not None:
                self.voice.state(session, 'thinking')
            self._submit((wav, self.request_id, self.score, session))
        self._back_to_listen(recorder)

    # -- bridge path (worker thread) ------------------------------------------------
    def _submit(self, job):
        if len(job) == 3:
            job = job + (None,)
        job = job + (time.monotonic(),)
        if not self.threaded:
            self._deliver(*job)
            return
        try:
            self.jobs.put_nowait(job)
        except queue.Full:
            scrub(job[0])
            self.events.append(('bridge', 'busy'))
            if job[3] is not None:
                self.voice.state(job[3], 'error', TEXT['busy'])
            else:
                self.notifier.toast(TEXT['busy'], ttl_s=5)

    def _work(self):
        while not self.stopping.is_set():
            try:
                job = self.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            self._deliver(*job)

    def _deliver(self, wav, request_id, score, session=None, queued_at=None):
        reply = None
        try:
            # Fail closed: a request whose voice modal was never confirmed visible is not sent.
            if session is not None and not session.wait_visible(WAKE_DECISION_S):
                outcome = 'not_visible'
            elif session is not None and session.lost:
                outcome = 'not_visible'
            elif queued_at is not None and time.monotonic() - queued_at > MAX_QUEUE_AGE_S:
                outcome = 'stale'           # never deliver an old voice command late
            elif self.stopping.is_set():
                outcome = 'stale'
            else:
                outcome, reply = self.bridge.deliver(wav, request_id, score)
        finally:
            scrub(wav)
            self.inflight.clear()
        self.events.append(('bridge', outcome))
        if outcome == 'not_configured':
            log.warning('voice bridge not configured (bridge.url unset); request %s dropped', request_id)
        if outcome == 'not_visible':
            log.error('request %s not sent: voice modal not visible (fail closed)', request_id)
            return
        if session is not None:
            if outcome in ('answered', 'sent'):
                text = reply.get('transcript') if reply else None
                self.voice.state(session, 'answered' if outcome == 'answered' else 'idle', text)
            else:
                self.voice.state(session, 'error', VOICE_TEXT.get(outcome, TEXT['failed']))
            return
        # No voice modal (no indicator adapter): ordinary toasts.
        if outcome in ('sent', 'answered'):
            self.notifier.toast(TEXT['sent'], ttl_s=10, level='info')
        else:
            text = VOICE_TEXT[outcome] if outcome in WAIT_OUTCOMES else TEXT.get(outcome, TEXT['failed'])
            self.notifier.toast(text, ttl_s=5, level='warning')

    @staticmethod
    def start_collect(cfg, peer_uid=None):
        """Acquire the protected 'mic-recording' lease, THEN open the spool. Fails closed."""
        ind, col = cfg['indicator'], cfg['collect']
        try:
            client = IndicatorClient(ind['socket'], peer_uid) if peer_uid is not None else IndicatorClient.from_config(ind)
            lease = Lease(client, 'mic-recording', ttl_s=ind['lease_ttl_s']).acquire()
        except IndicatorUnavailable as exc:
            raise CollectRefused('collect mode refused: no protected microphone indicator (%s). '
                                 'Toasts (log or https-transitional) cannot stand in for it.' % exc) from None
        spool = Spool(col['spool'], col['max_files'], col['max_bytes'])
        try:
            spool.ensure()
        except (SpoolError, OSError) as exc:
            lease.release()
            raise CollectRefused('collect spool unusable: %s' % exc) from None
        return spool, lease

    def cancel_reason(self):
        """Polled by the capture between bounded reads: any reason string stops capture."""
        if self.stopping.is_set():
            return 'stopping'
        if self.required_lease is not None and not self.required_lease.valid():
            return 'protected mic-listening indicator lost'
        if self.lease is not None and not self.lease.valid():
            return 'protected mic-recording indicator lost'
        return None

    def run_frames(self, frames):
        for frame in frames:
            reason = self.cancel_reason()
            if reason == 'stopping':
                break
            if reason:
                raise IndicatorUnavailable(reason)
            self.on_frame(frame)

    def listen_once(self, capture):
        """One capture under the current leases. Lease loss stops capture two ways: the capture
        polls cancel_reason between bounded reads, and each lease's on_lost callback closes
        (terminates and reaps) the capture child from the lease thread, independent of the
        reader. Raises IndicatorUnavailable on loss; returns at end of input or on stop. Any
        request in progress is dropped and its modal closed; the service stays usable."""
        for lease in (self.required_lease, self.lease):
            if lease is not None and hasattr(lease, 'add_on_lost'):
                lease.add_on_lost(lambda: capture.close('protected indicator lost'))
        try:
            self.run_frames(capture.frames(cancel=self.cancel_reason))
        except CaptureStopped as exc:
            if str(exc) != 'stopping':
                raise IndicatorUnavailable(str(exc)) from None
        finally:
            capture.close()
            if self.recorder is not None:
                recorder, self.recorder = self.recorder, None
                session = self.session
                self._back_to_listen(recorder)
                self.inflight.clear()
                if session is not None:
                    self.voice.state(session, 'idle')
            elif self.voice is not None and self.session is not None:
                self.voice.state(self.session, 'idle')

    def run(self, capture):
        """listen_once(), then stop for good: voice closed (wake sound stopped), collect lease
        released."""
        try:
            self.listen_once(capture)
        finally:
            self.stopping.set()
            if self.voice is not None:
                self.voice.close()
            if self.lease is not None:
                self.lease.release()

    def run_armed(self, open_capture, acquire, *, rearm_s=REARM_S, sleep=None):
        """Normal listening: hold a fresh mic-listening lease, capture under it, and when control
        takes it away because the glyph is not visible (display asleep or unknown, renderer gone),
        stop capture, wait and re-arm with a NEW lease and a NEW capture. Other adapter failures
        end the loop (exit 3). acquire() returns a held Lease or raises IndicatorUnavailable."""
        sleep = sleep or self.stopping.wait
        try:
            while not self.stopping.is_set():
                try:
                    lease = acquire()
                except IndicatorUnavailable as exc:
                    if not_visible(exc):
                        self.events.append(('armed', 'waiting'))
                    else:
                        raise
                    sleep(rearm_s)
                    continue
                self.required_lease = lease
                self.events.append(('armed', 'listening'))
                try:
                    self.listen_once(open_capture())
                    if not self.stopping.is_set() and not lease.valid():
                        raise IndicatorUnavailable('protected mic-listening indicator lost')
                    if not self.stopping.is_set():
                        return                      # end of input (tests, bench)
                except IndicatorUnavailable as exc:
                    if self.stopping.is_set():
                        return
                    log.warning('%s; capture stopped, re-arming when the glyph can be shown', exc)
                    self.events.append(('armed', 'lost'))
                finally:
                    self.required_lease = None
                    lease.release()
                sleep(rearm_s)
        finally:
            self.stopping.set()
            if self.voice is not None:
                self.voice.close()


def not_visible(exc):
    """The adapter exists and refused only because the protected glyph cannot be shown now."""
    text = str(exc)
    return 'indicator_not_visible' in text or 'lease_expired' in text or 'lease_unknown' in text or 'indicator lost' in text


def network_dropin(cfg):
    """systemd drop-in allowing only the bridge host and the control origin (IP literals)."""
    hosts = []
    for url in (cfg['bridge']['url'], cfg['notify']['url'] if cfg['notify']['backend'] == 'https-transitional' else None):
        if url:
            host = urlsplit(url).hostname
            for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP):
                if info[4][0] not in hosts:
                    hosts.append(info[4][0])
    lines = ['# Generated by lumenos-wakeword --print-network-dropin; regenerate when the',
             '# bridge or the Mirror address changes. The unit itself denies all IP traffic.',
             '[Service]']
    lines.append('IPAddressAllow=' + ' '.join(hosts) if hosts else '# no bridge/notify host configured')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(prog='lumenos-wakeword', description=__doc__.splitlines()[0])
    parser.add_argument('--config', default='/etc/lumenos/wakeword.json')
    parser.add_argument('--check', action='store_true', help='validate config and model hashes, then exit')
    parser.add_argument('--print-network-dropin', action='store_true')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format='%(levelname)s %(message)s')
    try:
        cfg = config_mod.load(args.config)
    except (OSError, config_mod.ConfigError) as exc:
        log.error('config: %s', exc)
        return 2
    if args.print_network_dropin:
        sys.stdout.write(network_dropin(cfg))
        return 0
    engine = WakeWordEngine.from_config(cfg)
    if args.check:
        print(json.dumps({'ok': True, 'model': cfg['model'], 'runtime': cfg['runtime'],
                          'collect': cfg['collect']['enabled'], 'bridge': bool(cfg['bridge']['url'])}))
        return 0
    spool = lease = listen_lease = None
    adapter = False                     # control's indicator adapter answered
    armed = cfg['indicator']['required_for_listening'] and not cfg['collect']['enabled']
    if cfg['collect']['enabled']:
        try:
            spool, lease = WakeWordService.start_collect(cfg)
        except CollectRefused as exc:
            log.error('%s', exc)
            return 3
        adapter = True
        log.warning('COLLECT MODE: trigger clips are saved to %s while the indicator lease holds', cfg['collect']['spool'])
    else:
        try:
            client = IndicatorClient.from_config(cfg['indicator'])
            listen_lease = Lease(client, 'mic-listening', ttl_s=cfg['indicator']['lease_ttl_s']).acquire()
            adapter = True
        except IndicatorUnavailable as exc:
            if armed and not_visible(exc):
                # The adapter is there; the glyph just cannot be shown now (display dark).
                adapter = True
                log.info('protected mic-listening indicator not visible yet (%s); waiting for the display', exc)
            elif armed:
                log.error('no protected mic-listening indicator (%s); refusing to listen', exc)
                return 3
            else:
                log.warning('no protected mic-listening indicator yet (%s); listening without one (transitional)', exc)
    voice = None
    if cfg['voice']['enabled'] and adapter:
        # The adapter answered, so it exists: the voice modal goes through it.
        sound = None
        if cfg['voice']['sound']:
            try:
                sound = WakeSound.load(cfg['voice']['sound_device'])
            except SoundError as exc:
                log.warning('no wake sound: %s', exc)
        voice = VoiceChannel(IndicatorClient.from_config(cfg['indicator']), sound=sound,
                             sound_guard_ms=cfg['request']['sound_guard_ms'])
    elif cfg['voice']['enabled']:
        log.warning('no indicator adapter: no voice modal and no wake sound; toasts only (transitional)')
    service = WakeWordService(cfg, engine, make_notifier(cfg['notify'], cfg['indicator']), BridgeClient(cfg['bridge']),
                              spool=spool, lease=lease, voice=voice)

    def stop(signum, _frame):
        service.stopping.set()
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    log.info('listening for %s (%s, threshold %.2f)', cfg['model'], cfg['runtime'], cfg['threshold'])
    first = [listen_lease]

    def acquire():
        held, first[0] = first[0], None
        if held is not None:
            return held
        return Lease(IndicatorClient.from_config(cfg['indicator']), 'mic-listening',
                     ttl_s=cfg['indicator']['lease_ttl_s']).acquire()
    try:
        if armed:
            # The microphone opens only under a held lease, and closes whenever it is lost.
            service.run_armed(lambda: ProcessCapture(cfg['capture']), acquire)
        else:
            service.run(ProcessCapture(cfg['capture']))
    except EOFError as exc:
        log.error('%s', exc)
        return 1
    except IndicatorUnavailable as exc:
        log.error('%s; stopped listening', exc)
        return 3
    finally:
        if first[0] is not None:
            first[0].release()
        if listen_lease is not None:
            listen_lease.release()
    return 0


if __name__ == '__main__':
    sys.exit(main())
