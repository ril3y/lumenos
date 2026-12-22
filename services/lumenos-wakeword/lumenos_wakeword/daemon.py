"""lumenos-wakeword: listen for "hey lumen", record the request, hand it to the voice bridge.

States: LISTEN (run the model on every 80 ms frame) -> RECORD (VAD-bounded request, model
paused) -> LISTEN (model state reset, refractory restarted). The bridge POST runs on one
worker thread with a one-slot queue, so capture never stalls and requests never pile up.

Privacy: in normal mode no audio touches the disk. Request audio lives in memory until the
POST finishes and is then zeroed. Only collect mode (explicit config flag, with an on-glass
indicator) writes clips, to the root-only spool.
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
from urllib.parse import urlsplit

import numpy as np

from . import config as config_mod
from .audio import ProcessCapture, scrub, wav_bytes
from .engine import FRAME, SAMPLE_RATE, Detector, WakeWordEngine
from .net import BridgeClient, make_notifier
from .spool import Spool, SpoolFull
from .vad import Recorder, make_vad

log = logging.getLogger('lumenos-wakeword')
RING_S = 2.0
CLIP_PRE_S, CLIP_POST_S = 1.5, 0.5          # the handoff's "2 s clip around the trigger"
INDICATOR_TTL_S, INDICATOR_EVERY_S = 3600, 3000

TEXT = {
    'listening': 'Listening…',
    'no_speech': "Didn't catch that",
    'sent': 'Thinking…',
    'not_configured': 'Voice bridge not configured',
    'failed': 'Voice bridge unavailable',
    'refused': 'Voice bridge refused the request',
    'backoff': 'Voice bridge unavailable',
    'busy': 'Still sending the last request',
    'collecting': 'Wake-word data collection is ON: clips around each trigger are saved on this Mirror',
}


class WakeWordService:
    def __init__(self, cfg, engine, notifier, bridge, *, spool=None, threaded=True):
        self.cfg = cfg
        self.engine = engine
        self.detector = Detector(cfg['threshold'], cfg['refractory_s'])
        self.notifier = notifier
        self.bridge = bridge
        self.spool = spool if cfg['collect']['enabled'] else None
        self.ring = np.zeros(int(RING_S * SAMPLE_RATE), dtype=np.int16)
        self.state = 'listen'
        self.recorder = None
        self.clip = None
        self.frames = 0
        self.last_indicator = None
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
        self._indicator()
        if self.clip is not None:
            self._clip_frame(frame)
        if self.state == 'listen':
            score = self.engine.process(frame)
            if self.detector.update(score):
                self._trigger(score)
        else:
            result = self.recorder.push(frame)
            if result is not None:
                self._finish(result)

    def _trigger(self, score):
        self.request_id = secrets.token_hex(8)
        self.score = score
        self.events.append(('trigger', round(score, 3)))
        log.info('wake word (score %.3f, request %s)', score, self.request_id)
        self.notifier.toast(TEXT['listening'], ttl_s=self.cfg['notify']['listening_ttl_s'])
        pre = int(self.cfg['request']['preroll_ms'] * SAMPLE_RATE / 1000)
        preroll = self.ring[len(self.ring) - pre:] if pre else None
        self.recorder = Recorder(make_vad(self.cfg['request']), self.cfg['request'],
                                 preroll=preroll, noise=self.ring)
        if self.spool is not None:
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
            try:
                path = self.spool.save('unreviewed', audio, 'trigger-%03d' % int(clip['score'] * 1000))
                self.events.append(('clip', path.name))
                log.info('collect: saved %s', path.name)
            except (SpoolFull, OSError) as exc:
                log.warning('collect: clip not saved: %s', exc)
            scrub(audio, *clip['audio'])

    def _finish(self, result):
        recorder, self.recorder = self.recorder, None
        self.events.append(('request', result))
        if result == 'no_speech':
            log.info('no request heard after the wake word')
            self.notifier.toast(TEXT['no_speech'], ttl_s=5)
        else:
            audio = recorder.audio()
            wav = wav_bytes(audio)
            scrub(audio)
            log.info('request %s: %.1f s (%s)', self.request_id, len(audio) / SAMPLE_RATE, result)
            self._submit((wav, self.request_id, self.score))
        recorder.scrub()
        self.engine.reset()
        self.detector.hold()
        self.state = 'listen'

    def _indicator(self):
        if self.spool is None:
            return
        every = int(INDICATOR_EVERY_S * SAMPLE_RATE / FRAME)
        if self.last_indicator is None or self.frames - self.last_indicator >= every:
            self.last_indicator = self.frames
            self.notifier.toast(TEXT['collecting'], ttl_s=INDICATOR_TTL_S, level='warning', slot='collect')

    # -- bridge path (worker thread) ------------------------------------------------
    def _submit(self, job):
        if not self.threaded:
            self._deliver(*job)
            return
        try:
            self.jobs.put_nowait(job)
        except queue.Full:
            scrub(job[0])
            self.events.append(('bridge', 'busy'))
            self.notifier.toast(TEXT['busy'], ttl_s=5)

    def _work(self):
        while not self.stopping.is_set():
            try:
                job = self.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            self._deliver(*job)

    def _deliver(self, wav, request_id, score):
        try:
            outcome = self.bridge.send(wav, request_id, score)
        finally:
            scrub(wav)
        self.events.append(('bridge', outcome))
        if outcome == 'not_configured':
            log.warning('voice bridge not configured (bridge.url unset); request %s dropped', request_id)
        level = 'info' if outcome == 'sent' else 'warning'
        self.notifier.toast(TEXT[outcome], ttl_s=10 if outcome == 'sent' else 5, level=level)

    def run(self, capture):
        try:
            for frame in capture.frames():
                if self.stopping.is_set():
                    break
                self.on_frame(frame)
        finally:
            self.stopping.set()
            capture.close()
            if self.spool is not None:
                self.notifier.clear_all()     # drop the collect-mode indicator with us


def network_dropin(cfg):
    """systemd drop-in allowing only the bridge host and the control origin (IP literals)."""
    hosts = []
    for url in (cfg['bridge']['url'], cfg['notify']['url'] if cfg['notify']['backend'] == 'control' else None):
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
    spool = None
    if cfg['collect']['enabled']:
        c = cfg['collect']
        spool = Spool(c['spool'], c['max_files'], c['max_bytes'])
        spool.ensure()
        log.warning('COLLECT MODE: trigger clips are saved to %s', c['spool'])
    service = WakeWordService(cfg, engine, make_notifier(cfg['notify']), BridgeClient(cfg['bridge']), spool=spool)

    def stop(signum, _frame):
        service.stopping.set()
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    capture = ProcessCapture(cfg['capture'])
    log.info('listening for %s (%s, threshold %.2f)', cfg['model'], cfg['runtime'], cfg['threshold'])
    try:
        service.run(capture)
    except EOFError as exc:
        log.error('%s', exc)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
