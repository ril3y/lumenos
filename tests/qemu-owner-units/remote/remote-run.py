#!/usr/bin/env python3
"""Remote boot runner for tests/qemu-owner-units.py --remote (copied to the remote host's run dir).

Serves the developer OS channel (public fixture files and throwaway server cert only) over HTTPS
on 127.0.0.1:PORT, which the guest reaches as 10.0.2.2, then runs ONE qemu boot with a deadline
and prints a JSON result line. Standard library only; works with macOS python3.
"""
import argparse
import functools
import http.server
import json
import os
import platform
import re
import ssl
import subprocess
import sys
import threading
import time


class Served(http.server.SimpleHTTPRequestHandler):
    """Static files, except that /os/channel.json(.sig) come from os/variants/<os/current-variant>/,
    and GET /harness/select/<variant> (TEST FIXTURE control, used by the guest driver between replay
    steps) switches that variant. Variant names are restricted to the directories that exist."""
    log_path = None

    def do_GET(self):
        root = os.path.realpath(self.directory)
        variants = os.path.join(root, 'os', 'variants')
        if self.path.startswith('/harness/select/'):
            name = self.path.rsplit('/', 1)[1]
            if not re.fullmatch(r'[a-z0-9-]{1,40}', name) or not os.path.isdir(os.path.join(variants, name)):
                self.send_error(404)
                return
            with open(os.path.join(root, 'os', 'current-variant'), 'w') as f:
                f.write(name + '\n')
            body = ('selected %s\n' % name).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in ('/os/channel.json', '/os/channel.json.sig'):
            with open(os.path.join(root, 'os', 'current-variant')) as f:
                current = f.read().strip()
            self.path = '/os/variants/%s/%s' % (current, self.path.rsplit('/', 1)[1])
        return super().do_GET()

    def log_message(self, fmt, *args):
        with open(self.log_path, 'a') as f:
            f.write('%s %s\n' % (time.strftime('%H:%M:%S'), fmt % args))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', required=True)
    ap.add_argument('--cert', required=True)
    ap.add_argument('--key', required=True)
    ap.add_argument('--port', type=int, required=True)
    ap.add_argument('--timeout', type=int, required=True)
    ap.add_argument('--serial', required=True)
    ap.add_argument('--request-log', required=True)
    ap.add_argument('argv', nargs=argparse.REMAINDER)
    a = ap.parse_args()
    argv = a.argv[1:] if a.argv and a.argv[0] == '--' else a.argv
    Served.log_path = a.request_log
    server = http.server.ThreadingHTTPServer(('127.0.0.1', a.port), functools.partial(Served, directory=a.root))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(a.cert, a.key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    version = subprocess.run([argv[0], '--version'], capture_output=True, text=True).stdout.splitlines()[0]
    t0 = time.time()
    timed_out = False
    with open(a.serial, 'w') as out:
        proc = subprocess.Popen(argv, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            code = proc.wait(timeout=a.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            code = proc.wait()
    server.shutdown()
    print(json.dumps({'exit': code, 'timed_out': timed_out, 'seconds': round(time.time() - t0),
                      'qemu_version': version, 'host': platform.node(), 'machine': platform.machine(),
                      'system': platform.platform()}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
