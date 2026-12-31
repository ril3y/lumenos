"""Reduced Boo UI using actual manifest/panel; synthetic HTTPS owner and fake playback only."""
import argparse
import asyncio
import importlib.util
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
from playwright.sync_api import sync_playwright, expect
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('apps_browser', ROOT / 'tests/control-apps-browser.py')
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)
M = json.loads((ROOT / 'apps/boo/app.json').read_text())
P = json.loads((ROOT / 'apps/boo/panel.json').read_text())


class Audio(B.FakeApps):
    def __init__(self):
        super().__init__(b'', b'')
        self.refuse = True
        B.MEDIA = [{**m, 'poster': False} for m in M['media']['bundled']]
        self.app = {'install': 'boo', 'id': 'boo', 'title': M['name'], 'version': M['version'], 'publisher': 'LumenOS',
                    'status': 'granted', 'capabilities': M['capabilities'], 'limits': M['limits'], 'grant_revision': 2,
                    'panel': P, 'media': B.MEDIA, 'playing': None, 'exceptions': [], 'consent_items': [],
                    'granted': {'capabilities': M['capabilities'], 'exceptions': []}, 'consent_wording': 1}

    def handle(self, route):
        req = route.request
        if req.method == 'POST' and req.url.endswith('/actions') and self.refuse:
            body = json.loads(req.post_data)
            if body['verb'] == 'media.play':
                self.refuse = False
                self.calls.append(('POST', '/owner/apps/boo/actions', body))
                return route.fulfill(status=400, json={'error': 'app_surface_invalid'})
        return super().handle(route)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--out', type=Path, required=True)
    out = parser.parse_args().out; out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp); key, cert = base / 'key', base / 'cert'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert), '-days', '1', '-subj', '/CN=localhost'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
        sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen()
        origin = 'https://127.0.0.1:' + str(sock.getsockname()[1])
        ready, stop, errors = threading.Event(), threading.Event(), []
        async def serve():
            control = B.R.Control(base, auth=B.Auth()); runner = B.web.AppRunner(B.R.create_app(control, origin=origin, networks=['127.0.0.0/8']), access_log=None)
            await runner.setup(); await B.web.SockSite(runner, sock, ssl_context=ctx).start(); ready.set()
            try:
                while not stop.is_set(): await asyncio.sleep(.05)
            finally: await runner.cleanup(); control.close()
        def thread():
            try: asyncio.run(serve())
            except BaseException as error: errors.append(error); ready.set()
        worker = threading.Thread(target=thread); worker.start(); assert ready.wait(15)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox'])
                for width, height in ((1120, 860), (390, 844)):
                    fake = Audio(); page = browser.new_page(viewport={'width': width, 'height': height}, ignore_https_errors=True)
                    page.route('**/owner/apps**', fake.handle); page.goto(origin + '/#apps/boo')
                    page.get_by_label('Mirror password', exact=True).fill('synthetic-password'); page.get_by_role('button', name='Sign in', exact=True).click()
                    view = page.locator('#view-apps'); expect(view.locator('.app-grid')).to_be_visible()
                    assert [t['label'] for t in P['tabs']] == ['Sounds']
                    expect(view.locator('.app-tile')).to_have_count(3)
                    expect(view.locator('video, .app-gallery')).to_have_count(0)
                    expect(view.get_by_role('tab', name='Gallery', exact=True)).to_have_count(0)
                    for row in M['media']['bundled']: expect(view.locator('.app-tile-title', has_text=row['title'])).to_be_visible()
                    play = view.locator('.app-tile-main').first; play.click()
                    expect(view.locator('.apps-result')).to_contain_text('That playback mode is not available for this clip.')
                    assert fake.app['playing'] is None
                    play.click(); expect(view.locator('.app-nowplaying').get_by_role('button', name='Stop', exact=True)).to_be_visible()
                    view.locator('.app-nowplaying').get_by_role('button', name='Stop', exact=True).click(); expect(view).to_contain_text('Nothing is playing.')
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    assert all(call[2]['args'] == {'media': 'creak', 'surface': 'audio'} for call in fake.calls if call[2] and call[2].get('verb') == 'media.play')
                    page.screenshot(path=str(out / ('boo-audio-%s.png' % width))); page.close()
                browser.close()
        finally: stop.set(); worker.join(10)
        assert not errors, errors
    print('Boo audio browser PASS: actual three-sound manifest/panel, refusal copy, play/Stop; 1120/390; no sound')


if __name__ == '__main__': main()
