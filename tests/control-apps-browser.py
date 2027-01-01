"""Synthetic HTTPS Apps walkthrough. The real owner server serves the built site and sign-in;
every /owner/apps route is a Playwright fake holding one store app (Boo) in memory, so no store,
package helper, media player or device is touched. Saves desktop and phone screenshots."""
import argparse
import asyncio
import io
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from urllib.parse import unquote, urlsplit
from aiohttp import web
from playwright.sync_api import sync_playwright, expect
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402
from owner_fit import fits, shoot  # noqa: E402

CAPS = ['display:card', 'display:stage', 'media:play', 'panel']
MEDIA = [
    {'id': 'creak', 'title': 'Creak', 'kind': 'audio', 'seconds': 4, 'poster': False},
    {'id': 'whisper', 'title': 'Whisper', 'kind': 'audio', 'seconds': 6, 'poster': False},
    {'id': 'face', 'title': 'Face', 'kind': 'video', 'seconds': 8, 'poster': True, 'stage': True},
]
PANEL = {'schema': 1, 'tabs': [
    {'id': 'scares', 'label': 'Scares', 'blocks': [{'type': 'now-playing'}, {'type': 'media-grid', 'media': ['creak', 'whisper', 'face']}]},
    {'id': 'gallery', 'label': 'Gallery', 'blocks': [{'type': 'gallery'}]},
    # A block type this Mirror does not draw yet: must show the quiet placeholder, never crash.
    {'id': 'watch', 'label': 'Watch', 'blocks': [{'type': 'preview'}, {'type': 'no-such-block'}]},
]}


class Auth:
    async def check(self, password=None):
        return 'synthetic' if password in (None, 'synthetic-password') else None


def poster_bytes():
    from PIL import Image, ImageDraw
    image = Image.new('RGB', (640, 400), (8, 10, 10))
    draw = ImageDraw.Draw(image)
    draw.ellipse((220, 70, 420, 330), outline=(193, 243, 226), width=6)
    draw.ellipse((270, 160, 300, 190), fill=(193, 243, 226))
    draw.ellipse((340, 160, 370, 190), fill=(193, 243, 226))
    draw.arc((270, 220, 370, 290), 200, 340, fill=(193, 243, 226), width=6)
    out = io.BytesIO()
    image.save(out, 'JPEG', quality=85)
    return out.getvalue()


def clip_bytes(folder):
    path = folder / 'face.webm'
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=size=320x200:rate=10', '-t', '2', '-c:v', 'libvpx-vp9', str(path)], check=True)
    return path.read_bytes()


class FakeApps:
    """The /owner/apps contract, in memory."""

    def __init__(self, poster, clip):
        self.poster, self.clip, self.calls = poster, clip, []
        self.app = None
        self.others = []   # other pending installs, to prove consent ticks never carry between proposals
        self.checked = '2026-12-28T21:05:00Z'

    def installed(self):
        return ([self.app] if self.app else []) + self.others

    def state(self):
        store_app = {'id': 'boo', 'title': 'Boo', 'summary': 'Spooky sounds and a face in the glass. Scare the family from your phone.',
                     'version': '1.0.0', 'publisher': 'lumenos', 'capabilities': CAPS, 'limits': {'stageMaxS': 15}, 'installed': bool(self.app)}
        return {'schema': 1, 'store': {'revision': 3, 'checked_utc': self.checked, 'error': None, 'apps': [store_app]}, 'installed': self.installed()}

    def handle(self, route):
        request = route.request
        path = urlsplit(request.url).path
        method = request.method
        body = json.loads(request.post_data) if request.post_data else None
        self.calls.append((method, path, body))
        parts = [unquote(p) for p in path.split('/')[3:]]
        if method == 'GET' and parts and parts[-1] in ('poster', 'clip'):
            if parts[-1] == 'poster':
                return route.fulfill(status=200, body=self.poster, content_type='image/jpeg')
            return route.fulfill(status=200, body=self.clip, content_type='video/webm')
        if method == 'GET' and not parts:
            return route.fulfill(json=self.state())
        if parts == ['store', 'refresh'] and method == 'POST':
            self.checked = '2026-12-29T09:30:00Z'
            return route.fulfill(json=self.state())
        if parts == ['store', 'install'] and method == 'POST':
            assert body == {'id': 'boo'}, body
            self.app = {'install': 'boo', 'id': 'boo', 'title': 'Boo', 'version': '1.0.0', 'publisher': 'lumenos', 'status': 'pending_consent',
                        'capabilities': CAPS, 'limits': {'stageMaxS': 15}, 'grant_revision': 1, 'panel': PANEL, 'media': MEDIA, 'playing': None,
                        'exceptions': ['stage-without-card', 'sound-without-card'],
                        'consent_items': ['display:stage', 'stage-without-card', 'sound-without-card'], 'granted': None,
                        'consent_wording': 2}
            return route.fulfill(json={'installed': self.app})
        if not self.app or parts[0] != 'boo':
            return route.fulfill(status=404, json={'error': 'app_not_found'})
        if method == 'DELETE' and len(parts) == 1:
            self.app = None
            return route.fulfill(json={'removed': True})
        verb = parts[1] if len(parts) > 1 else ''
        if verb == 'consent':
            # Tier-3 items need the password again (as the real route): the page sends what was ticked.
            assert set(body) in ({'grant_revision'}, {'grant_revision', 'approved', 'password', 'wording'}) and body['grant_revision'] == 1, body
            assert 'approved' not in body or body['wording'] == 2, body
            if 'approved' in body and body['password'] != 'right':
                return route.fulfill(status=401, json={'error': 'apps_password_required'})
            self.consented = body
            self.app['status'] = 'granted'
            caps = [c for c in CAPS if c != 'display:stage' or c in body.get('approved', [])]
            self.app['granted'] = {'capabilities': caps, 'exceptions': [e for e in body.get('approved', []) if '-without-' in e]}
        elif verb == 'revoke':
            self.app['status'], self.app['playing'] = 'revoked', None
        elif verb == 'actions':
            if self.app['status'] != 'granted':
                return route.fulfill(status=403, json={'error': 'app_not_granted'})
            if body['verb'] == 'media.play':
                media = next(m for m in MEDIA if m['id'] == body['args']['media'])
                if self.app['playing']:
                    return route.fulfill(status=409, json={'error': 'media_busy'})
                self.app['playing'] = {'media': media['id'], 'surface': body['args']['surface'], 'title': media['title']}
            elif body['verb'] == 'media.stop':
                self.app['playing'] = None
        else:
            return route.fulfill(status=404, json={'error': 'not_found'})
        return route.fulfill(json={'installed': self.app})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        poster, clip = poster_bytes(), clip_bytes(base)
        key, cert = base / 'key', base / 'cert'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert), '-days', '1', '-subj', '/CN=localhost'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        origin = 'https://127.0.0.1:' + str(sock.getsockname()[1])
        ready, stop, errors, clock = threading.Event(), threading.Event(), [], [1000.]

        async def serve():
            control = R.Control(base, auth=Auth(), clock=lambda: clock[0])
            runner = web.AppRunner(R.create_app(control, origin=origin, networks=['127.0.0.0/8']), access_log=None)
            await runner.setup()
            await web.SockSite(runner, sock, ssl_context=ctx).start()
            ready.set()
            try:
                while not stop.is_set():
                    await asyncio.sleep(.05)
            finally:
                await runner.cleanup()
                control.close()

        def thread():
            try:
                asyncio.run(serve())
            except BaseException as error:
                errors.append(error)
                ready.set()
        worker = threading.Thread(target=thread)
        worker.start()
        assert ready.wait(5)
        try:
            assert not errors, errors
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox'])
                for name, width, height, scale in [('desktop', 1120, 860, 1), ('phone', 540, 960, 2)]:
                    clock[0] += 661
                    fake = FakeApps(poster, clip)
                    page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=scale, ignore_https_errors=True)
                    js = []
                    page.on('pageerror', lambda error: js.append(str(error)))
                    page.route('**/owner/apps**', fake.handle)
                    shot = lambda label: (page.wait_for_timeout(350), page.screenshot(path=str(args.out / ('apps-%s-%s.png' % (label, name)))))
                    # Laptops: one screen (no page or column scroll) at 1440x900 and 1120x860, with screenshots at those sizes and 390x844.
                    one_screen = lambda label: (fits(page, 'apps ' + label), shoot(page, args.out, 'apps-' + label)) if name == 'desktop' else None
                    no_overflow = lambda: page.evaluate('document.documentElement.scrollWidth<=innerWidth && document.querySelector(".content").scrollWidth<=document.querySelector(".content").clientWidth')
                    page.goto(origin + '/#apps/store')
                    page.get_by_label('Mirror password', exact=True).fill('synthetic-password')
                    page.get_by_role('button', name='Sign in', exact=True).click()
                    view = page.locator('#view-apps')
                    expect(page.locator('.rail [data-view=apps]')).to_have_attribute('aria-current', 'page')
                    expect(page.locator('.planned')).to_have_count(0)
                    # Store
                    expect(view.get_by_role('tab', name='Store')).to_have_attribute('aria-selected', 'true')
                    expect(view).to_contain_text('Spooky sounds and a face in the glass.')
                    expect(view.locator('.apps-store .chip')).to_have_text(['Messages', 'Full screen', 'Sounds & videos', 'Control tab'])
                    view.get_by_role('button', name='Check store', exact=True).click()
                    expect(view.locator('.apps-checked')).to_contain_text('Dec 29, 2026')
                    assert no_overflow(), name
                    shot('store')
                    one_screen('store')
                    # Install -> consent. Two other pending installs ride along: Zap (same items, current wording) and
                    # Olde (a wording version this page does not render).
                    other = lambda install, title, wording: {
                        'install': install, 'id': install, 'title': title, 'version': '1.0.0', 'publisher': 'lumenos',
                        'status': 'pending_consent', 'capabilities': CAPS, 'limits': {'stageMaxS': 15}, 'grant_revision': 4,
                        'panel': None, 'media': [], 'playing': None, 'exceptions': ['stage-without-card', 'sound-without-card'],
                        'consent_items': ['display:stage', 'stage-without-card', 'sound-without-card'], 'granted': None,
                        'consent_wording': wording}
                    fake.others = [other('zap', 'Zap', 2), other('olde', 'Olde', 1)]
                    view.get_by_role('button', name='Install Boo', exact=True).click()
                    consent = view.locator('.apps-consent')
                    expect(consent).to_contain_text('Boo by lumenos asks to:')
                    expect(consent.locator('li')).to_have_text(['Show messages on the Mirror', 'Play its sounds and videos on the Mirror', 'Add a control tab here'])
                    # Sensitive items: one checkbox each, all off by default.
                    expect(consent.get_by_role('group', name='Optional permissions').get_by_role('checkbox')).to_have_count(1)
                    expect(consent.get_by_role('group', name='Exceptions — these hide signs people nearby would normally see.').get_by_role('checkbox')).to_have_count(2)
                    checks = consent.locator('.apps-ask-check')
                    expect(checks).to_have_text(['Take over the whole Mirror screen for up to 15 seconds',
                                                 'Hide the playing label on full-screen videos from Boo',
                                                 'Play sounds from Boo without an on-screen card'])
                    assert all(not c.is_checked() for c in consent.get_by_role('checkbox').all())
                    assert page.evaluate('location.hash') == '#apps/boo'
                    expect(view.get_by_role('tab', name='Boo needs OK')).to_have_attribute('aria-selected', 'true')
                    assert no_overflow(), name
                    shot('consent')
                    one_screen('consent')
                    consent.get_by_role('checkbox', name='Take over the whole Mirror screen for up to 15 seconds').check()
                    consent.get_by_role('checkbox', name='Hide the playing label on full-screen videos from Boo').check()
                    shot('consent-ticked')
                    # Another proposal never inherits Boo's ticks.
                    view.get_by_role('tab', name='Zap needs OK').click()
                    zap = view.locator('.apps-consent')
                    expect(zap).to_contain_text('Zap by lumenos asks to:')
                    assert [c.is_checked() for c in zap.get_by_role('checkbox').all()] == [False, False, False]
                    # A wording version this page cannot render: nothing can be ticked or sent.
                    view.get_by_role('tab', name='Olde needs OK').click()
                    olde = view.locator('.apps-consent')
                    expect(olde).to_contain_text('This page is out of date for those')
                    boxes = olde.get_by_role('checkbox').all()
                    assert boxes and all(b.is_disabled() and not b.is_checked() for b in boxes)
                    shot('consent-stale-wording')
                    fake.others = []
                    # Back on Boo the card is fresh too: tick again.
                    view.get_by_role('tab', name='Boo needs OK').click()
                    consent = view.locator('.apps-consent')
                    expect(consent).to_contain_text('Boo by lumenos asks to:')
                    assert all(not c.is_checked() for c in consent.get_by_role('checkbox').all())
                    consent.get_by_role('checkbox', name='Take over the whole Mirror screen for up to 15 seconds').check()
                    consent.get_by_role('checkbox', name='Hide the playing label on full-screen videos from Boo').check()
                    view.get_by_role('button', name='Allow', exact=True).click()
                    # The shared password dialog: a wrong password reopens it; the right one sends exactly what was ticked.
                    dialog = page.get_by_role('dialog', name='Confirm with your Mirror password')
                    dialog.get_by_label('Mirror password').fill('wrong')
                    dialog.get_by_role('button', name='Allow', exact=True).click()
                    expect(dialog).to_contain_text('Try again')
                    dialog.get_by_label('Mirror password').fill('right')
                    dialog.get_by_role('button', name='Allow', exact=True).click()
                    expect(dialog).to_have_count(0)
                    expect(view.locator('.app-frame')).to_be_visible()
                    assert getattr(fake, 'consented', None) == {'grant_revision': 1, 'approved': ['display:stage', 'stage-without-card'], 'password': 'right', 'wording': 2}, getattr(fake, 'consented', None)
                    # Scares, idle
                    frame = view.locator('.app-frame')
                    expect(frame.locator('.app-frame-head')).to_contain_text('by lumenos · an installed app, separate from LumenOS itself')
                    expect(frame.get_by_role('tab', name='Scares')).to_have_attribute('aria-selected', 'true')
                    expect(frame.locator('.app-nowplaying')).to_contain_text('Nothing is playing.')
                    expect(frame.locator('.app-stopbar')).to_have_count(0)
                    assert no_overflow(), name
                    shot('scares-idle')
                    one_screen('scares-idle')
                    # Audio plays at once as a sound.
                    frame.get_by_role('button', name='Creak').click()
                    expect(frame.locator('.app-stopbar')).to_contain_text('Creak')
                    assert any(c[2] == {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}} for c in fake.calls), fake.calls[-3:]
                    # Full-screen video: the owner allowed the full screen and the clip has a sound, so the tile is on and says so.
                    face = frame.locator('.app-tile-main', has_text='Face')
                    expect(face).to_contain_text('full screen')
                    expect(face).to_be_enabled()
                    expect(face).to_have_attribute('title', 'Plays full screen on the Mirror with its sound')
                    assert not any(c[2].get('args', {}).get('surface') == 'stage' for c in fake.calls if isinstance(c[2], dict))
                    # Something already playing: the server's refusal reads in plain words.
                    frame.get_by_role('button', name='Whisper').click()
                    expect(view.locator('.apps-result')).to_contain_text('Something else is already playing')
                    assert no_overflow(), name
                    shot('scares-playing')
                    one_screen('scares-playing')
                    # Polling while playing picks up a stop made elsewhere.
                    fake.app['playing'] = None
                    expect(frame.locator('.app-stopbar')).to_have_count(0, timeout=8000)
                    # One tap plays the video full screen; the same Stop bar ends it.
                    face.click()
                    expect(frame.locator('.app-stopbar')).to_contain_text('Face')
                    expect(frame.locator('.app-stopbar')).to_contain_text('Full screen on the Mirror')
                    assert any(c[2] == {'verb': 'media.play', 'args': {'media': 'face', 'surface': 'stage'}} for c in fake.calls[-4:]), fake.calls[-4:]
                    assert no_overflow(), name
                    frame.locator('.app-stopbar button').click()
                    expect(frame.locator('.app-stopbar')).to_have_count(0)
                    assert any(c[2] == {'verb': 'media.stop', 'args': {}} for c in fake.calls[-4:]), fake.calls[-4:]
                    # A video the Mirror cannot show (no sound), and an app not allowed the full screen: off, with the reason.
                    saved = fake.app['media'], fake.app['granted']
                    fake.app['media'] = [dict(m, stage=False) if m['id'] == 'face' else m for m in MEDIA]
                    page.reload()
                    face = page.locator('.app-frame .app-tile-main', has_text='Face')
                    expect(face).to_contain_text('plays only here')
                    expect(face).to_be_disabled()
                    expect(face).to_have_attribute('title', 'This video has no sound to play with on the Mirror, so it plays only here.')
                    fake.app['media'] = saved[0]
                    fake.app['granted'] = dict(saved[1], capabilities=[c for c in saved[1]['capabilities'] if c != 'display:stage'])
                    page.reload()
                    face = page.locator('.app-frame .app-tile-main', has_text='Face')
                    expect(face).to_be_disabled()
                    expect(face).to_have_attribute('title', 'You did not allow this app to use the full screen, so its videos play only here. To change that, turn the app off, then allow it again with that box ticked.')
                    fake.app['granted'] = saved[1]
                    page.reload()
                    frame = view.locator('.app-frame')
                    expect(frame.locator('.app-tile-main', has_text='Face')).to_be_enabled()
                    # Unknown blocks: quiet placeholder.
                    frame.get_by_role('tab', name='Watch').click()
                    expect(frame.locator('.app-block-quiet')).to_have_count(2)
                    expect(frame).to_contain_text('Not available on this Mirror yet.')
                    assert page.evaluate('location.hash') == '#apps/boo/watch'
                    # Gallery viewer
                    frame.get_by_role('tab', name='Gallery').click()
                    expect(frame.locator('.app-poster img')).to_have_count(1)
                    page.wait_for_function('document.querySelector(".app-poster img").naturalWidth > 0')
                    shot('gallery')
                    one_screen('gallery')
                    frame.get_by_role('button', name='Watch Face').click()
                    viewer = page.locator('dialog.app-viewer')
                    expect(viewer).to_be_visible()
                    expect(viewer.locator('video')).to_have_attribute('src', '/owner/apps/boo/media/face/clip')
                    page.wait_for_function('document.querySelector("dialog.app-viewer video").readyState >= 1', timeout=5000)
                    shot('gallery-viewer')
                    expect(viewer.get_by_role('button', name='Play on the Mirror')).to_be_enabled()
                    expect(viewer).to_contain_text('Plays full screen on the Mirror with its sound')
                    viewer.get_by_role('button', name='Close').click()
                    expect(viewer).to_have_count(0)
                    # Installed: Turn off and Remove need a second press.
                    view.get_by_role('tab', name='Installed').click()
                    assert page.evaluate('location.hash') == '#apps'
                    row = view.locator('.apps-row', has_text='Boo')
                    expect(row).to_contain_text('On')
                    shot('installed')
                    one_screen('installed')
                    row.get_by_role('button', name='Turn off Boo').click()
                    assert fake.app['status'] == 'granted'
                    row.get_by_role('button', name='Confirm turn off').click()
                    expect(row.locator('.chip').first).to_have_text('Turned off')
                    row.get_by_role('button', name='Remove Boo').click()
                    row.get_by_role('button', name='Confirm remove').click()
                    expect(view.locator('.apps-empty')).to_contain_text('No apps installed yet.')
                    # Unknown sub-routes of other sections (and of old one-view aliases) still go Home; unknown installs fall back to Installed.
                    page.evaluate("location.hash='#voice/x'")
                    expect(page.locator('.rail [data-view=home]')).to_have_attribute('aria-current', 'page')
                    page.evaluate("location.hash='#apps/ghost'")
                    expect(view.get_by_role('tab', name='Installed')).to_have_attribute('aria-selected', 'true')
                    assert not js, js
                    page.close()
                browser.close()
        finally:
            stop.set()
            worker.join(5)
    print('apps browser walkthrough passed; screenshots in', args.out)


if __name__ == '__main__':
    main()
