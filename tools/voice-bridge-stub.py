#!/usr/bin/env python3
"""Reference voice-bridge receiver for lumenos-wakeword: a test target until the real bridge
(/fast-pool/home-ril3y/hermes-voice-handoff.md) exists. It accepts the WAV a Mirror posts,
checks it, logs METADATA ONLY (size, duration, format, request id, score, peer) and throws
the audio away. No speech-to-text, no Hermes, nothing written to disk.

  python3 tools/voice-bridge-stub.py --bind 127.0.0.1 --port 8790
  python3 tools/voice-bridge-stub.py --bind 192.168.1.10 --port 8790 --token-file ~/.wakeword-bridge-token

Mirror side: bridge.url = "http://<zeus-ip>:8790/utterance" with "allow_plaintext": true
(LAN IP literal only), or put it behind TLS and use https with bridge.ca_file.

Device -> bridge protocol (what the real bridge should accept too):
  POST <path>  Content-Type: audio/wav  (16 kHz mono 16-bit PCM, <= 20.5 s)
  X-Lumen-Request-Id: 16 hex   X-Lumen-Wake-Score: 0.000-1.000   X-Lumen-Source: mirror
  Authorization: Bearer <token>   (optional; required when the bridge is given a token)
  -> 202 {"status":"accepted","request_id":...}. The answer reaches the glass as a Hermes card.
"""
import argparse
import hmac
import io
import json
import re
import sys
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BYTES = 1 << 20


def inspect_wav(raw):
    with wave.open(io.BytesIO(raw), 'rb') as w:
        meta = {'channels': w.getnchannels(), 'sample_width': w.getsampwidth(),
                'rate': w.getframerate(), 'frames': w.getnframes()}
    meta['duration_s'] = round(meta['frames'] / meta['rate'], 3) if meta['rate'] else 0
    return meta


def make_handler(path, token, delay_s, log):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'voice-bridge-stub/1'
        sys_version = ''

        def log_message(self, *args):
            pass

        def reply(self, status, value):
            body = json.dumps(value).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close')
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass                      # the device gave up (its timeout); nothing to do

        def do_POST(self):
            entry = {'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'peer': self.client_address[0],
                     'request_id': self.headers.get('X-Lumen-Request-Id'), 'score': self.headers.get('X-Lumen-Wake-Score'),
                     'source': self.headers.get('X-Lumen-Source')}
            try:
                if self.path != path:
                    return self.reply(404, {'error': 'not_found'})
                if token and not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                    entry['result'] = 'unauthorized'
                    return self.reply(401, {'error': 'unauthorized'})
                if self.headers.get('Content-Type') != 'audio/wav':
                    entry['result'] = 'bad_type'
                    return self.reply(415, {'error': 'audio_wav_required'})
                rid = entry['request_id'] or ''
                if not re.fullmatch(r'[0-9a-f]{16}', rid):
                    entry['result'] = 'bad_request_id'
                    return self.reply(400, {'error': 'request_id_invalid'})
                try:
                    length = int(self.headers.get('Content-Length', '-1'))
                except ValueError:
                    length = -1
                if not 44 < length <= MAX_BYTES:
                    entry['result'] = 'bad_length'
                    return self.reply(413, {'error': 'length'})
                raw = bytearray(self.rfile.read(length))
                try:
                    meta = inspect_wav(bytes(raw))
                finally:
                    raw[:] = bytes(len(raw))       # discard the audio
                entry.update(bytes=length, **meta)
                if (meta['channels'], meta['sample_width'], meta['rate']) != (1, 2, 16000) or meta['duration_s'] > 20.5:
                    entry['result'] = 'bad_format'
                    return self.reply(422, {'error': 'need_16k_mono_s16_le_20s'})
                if delay_s:
                    time.sleep(delay_s)
                entry['result'] = 'accepted'
                return self.reply(202, {'status': 'accepted', 'request_id': rid})
            except (wave.Error, EOFError):
                entry['result'] = 'bad_wav'
                return self.reply(400, {'error': 'wav_invalid'})
            finally:
                log(entry)
    return Handler


def serve(bind, port, path='/utterance', token=None, delay_s=0.0, log=None):
    log = log or (lambda e: print(json.dumps(e), flush=True))
    server = ThreadingHTTPServer((bind, port), make_handler(path, token, delay_s, log))
    server.daemon_threads = True
    return server


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--bind', default='127.0.0.1')
    p.add_argument('--port', type=int, default=8790)
    p.add_argument('--path', default='/utterance')
    p.add_argument('--token-file', help='require Authorization: Bearer <contents>')
    p.add_argument('--delay-s', type=float, default=0.0, help='answer slowly (timeout testing)')
    args = p.parse_args(argv)
    token = open(args.token_file).read().strip() if args.token_file else None
    server = serve(args.bind, args.port, args.path, token, args.delay_s)
    print(json.dumps({'listening': '%s:%d%s' % (args.bind, server.server_address[1], args.path)}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
