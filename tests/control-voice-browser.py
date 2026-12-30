"""Synthetic HTTPS Voice walkthrough. No host units, PAM, microphone or device calls: the voice
helper and service control are in-memory fakes behind the real owner routes."""
import argparse
import asyncio
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from aiohttp import web
from playwright.sync_api import sync_playwright, expect
from owner_fit import fits, shoot
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402

TOKEN = 'synthetic-bridge-token-1234'


class Auth:
    async def check(self, password=None):
        return 'synthetic' if password in (None, 'synthetic-password') else None


class Voice:
    def __init__(self):
        self.reset()

    def reset(self):
        self.calls, self.mic, self.token, self.settings = [], False, False, None

    async def request(self, v):
        self.calls.append(v)
        if v['op'] == 'configure':
            self.settings = v['settings']
            self.token = (self.token or 'token' in v) and not v.get('clear_token')
        return {'configured': self.settings is not None, 'settings': self.settings, 'config_error': None, 'token_set': self.token, 'microphone_allowed': self.mic}


class Services:
    def __init__(self):
        import json
        self.registry = {p.stem: json.loads(p.read_text()) for p in (BASE / 'services').glob('*.json')}
        self.reset()

    def reset(self):
        self.calls, self.row = [], {'mode': 'off', 'active': 'inactive'}

    def entries(self):
        return self.registry

    async def request(self, v):
        self.calls.append(v)
        if v['op'] == 'mode':
            self.row = {'mode': v['mode'], 'active': 'active' if v['mode'] == 'automatic' else 'inactive'}
        return dict(self.row)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        key, cert = base / 'key', base / 'cert'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert), '-days', '1', '-subj', '/CN=localhost'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        origin = 'https://127.0.0.1:' + str(sock.getsockname()[1])
        ready, stop, errors = threading.Event(), threading.Event(), []
        voice, services, clock, holder = Voice(), Services(), [1000.], {}

        async def serve():
            control = R.Control(base, auth=Auth(), clock=lambda: clock[0])
            holder['control'] = control
            R.indicator_for(control).awake=lambda:True
            runner = web.AppRunner(R.create_app(control, origin=origin, networks=['127.0.0.0/8'], voice_client=voice, service_client=services), access_log=None)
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
                for width, height, scale in [(1120, 860, 1), (540, 960, 2), (390, 844, 2)]:
                    clock[0] += 661
                    voice.reset()
                    services.reset()
                    page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=scale, ignore_https_errors=True)
                    js = []
                    page.on('pageerror', lambda error: js.append(str(error)))
                    page.goto(origin + '/#voice')
                    page.get_by_label('Mirror password', exact=True).fill('synthetic-password')
                    page.get_by_role('button', name='Sign in', exact=True).click()
                    view = page.locator('#view-voice')
                    expect(view.locator('.voice-state')).to_contain_text('Off')
                    # Microphone blocked: the link to Camera & microphone, and no way to turn on.
                    expect(view.get_by_role('link', name='Allow it in Camera & microphone')).to_have_attribute('href', '#privacy')
                    expect(view.get_by_role('button', name='Turn on Hey Lumen', exact=True)).to_be_disabled()
                    expect(view.get_by_role('button', name='Turn off', exact=True)).to_have_count(0)
                    page.screenshot(path=str(args.out / ('voice-blocked-%s-dpr%s.png' % (width, scale))), full_page=True)
                    voice.mic = True
                    page.get_by_role('button', name='Refresh voice status', exact=True).click()
                    expect(view.get_by_role('button', name='Turn on Hey Lumen', exact=True)).to_be_enabled()
                    assert view.locator('input[name=bridge_url]').input_value() == ''
                    assert view.locator('input[name=start_timeout_s]').input_value() == '6'
                    assert view.locator('input[name=silence_ms]').input_value() == '1300'
                    view.get_by_label('Agent address (voice bridge)').fill('http://192.168.1.50:8765/voice')
                    view.get_by_label('Agent token').fill(TOKEN)
                    view.get_by_label('Wait for speech (seconds)').fill('7')
                    dialog = page.locator('dialog.pw-confirm')
                    view.get_by_role('button', name='Turn on Hey Lumen', exact=True).click()
                    expect(dialog).to_be_visible()
                    dialog.get_by_role('button', name='Cancel', exact=True).click()
                    expect(dialog).to_be_hidden()
                    expect(page.locator('.voice-result')).to_have_text('Cancelled. Nothing was changed.')
                    assert not [c for c in voice.calls if c['op'] == 'configure']
                    view.get_by_role('button', name='Turn on Hey Lumen', exact=True).click()
                    dialog.get_by_label('Mirror password', exact=True).fill('wrong')
                    dialog.get_by_role('button', name='Turn on Hey Lumen', exact=True).click()
                    expect(dialog).to_contain_text('Password not confirmed')
                    dialog.get_by_label('Mirror password', exact=True).fill('synthetic-password')
                    dialog.get_by_role('button', name='Turn on Hey Lumen', exact=True).click()
                    expect(dialog).to_be_hidden()
                    expect(page.locator('.voice-result')).to_have_text('Hey Lumen is waiting for the Mirror’s microphone sign.')
                    expect(view.locator('.voice-state')).to_contain_text('Waiting for the Mirror’s microphone sign')
                    configure = [c for c in voice.calls if c['op'] == 'configure']
                    assert configure == [{'op': 'configure', 'settings': {'threshold': 0.3, 'bridge_url': 'http://192.168.1.50:8765/voice', 'start_timeout_s': 7, 'silence_ms': 1300}, 'token': TOKEN}], configure
                    assert [c for c in services.calls if c['op'] != 'status'][-1]['mode'] == 'automatic', services.calls
                    # The token is never put back into the page.
                    assert TOKEN not in page.content()
                    expect(view.get_by_label('Agent token')).to_have_value('')
                    expect(view.get_by_label('Agent token')).to_have_attribute('placeholder', 'Stored — leave blank to keep it')
                    # The Mirror confirms the glyph: armed, then a wake shows in the status.
                    indicator = R.indicator_for(holder['control'])
                    indicator.awake=lambda:True
                    indicator.leases['walk'] = {'kind': 'mic-listening', 'created':0, 'expires':10**12, 'hold':10**12, 'confirmed':True, 'revoked':False}
                    indicator._refresh_kind();indicator.acknowledge(indicator.indicator_seq,indicator.voice_seq,'shown','cleared')
                    indicator.last_wake_utc, indicator.last_result = 2000000000, 'answered'
                    expect(view.locator('.voice-state')).to_contain_text('Listening for',timeout=7000)  # passive refresh, no manual click
                    expect(view).to_contain_text('the agent answered')
                    # An agent address with a host name is refused with owner text.
                    view.get_by_label('Agent address (voice bridge)').fill('https://zeus.example/voice')
                    view.get_by_role('button', name='Save and restart', exact=True).click()
                    dialog.get_by_label('Mirror password', exact=True).fill('synthetic-password')
                    dialog.get_by_role('button', name='Save and restart', exact=True).click()
                    expect(page.locator('.voice-result')).to_contain_text('IP address, not a host name')
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), width
                    expect(page.get_by_role('navigation', name='System sections').get_by_role('link', name='Voice', exact=True)).to_have_attribute('aria-current', 'page')
                    # Sub-tabs scroll with the view (no sticky bar): from the top, the shown tab is scrolled into the strip.
                    page.locator('.content').evaluate('c => c.scrollTo(0, 0)')
                    expect(page.locator('[data-tab=voice]')).to_be_in_viewport(ratio=.99)
                    page.screenshot(path=str(args.out / ('voice-%s-dpr%s.png' % (width, scale))), full_page=True)
                    if width == 1120:  # one screen on laptops; tiles at 1440, 1120 and 390
                        fits(page, 'voice')
                        shoot(page, args.out, 'voice')
                    indicator.leases.clear()
                    view.get_by_role('button', name='Turn off', exact=True).click()
                    expect(page.locator('.voice-result')).to_have_text('Hey Lumen is off.')
                    expect(view.locator('.voice-state')).to_contain_text('Off')
                    assert [c for c in services.calls if c['op'] != 'status'][-1]['mode'] == 'off'
                    page.route('**/owner/voice',lambda route:route.fulfill(status=503,json={'error':'voice_unavailable'}))
                    page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.locator('.voice-state')).to_contain_text('Not checked')
                    expect(view.get_by_role('button',name='Turn on Hey Lumen',exact=True)).to_be_disabled()
                    expect(page.get_by_role('button',name='Refresh voice status',exact=True)).to_be_enabled()
                    page.unroute('**/owner/voice');page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.locator('.voice-state')).to_contain_text('Off')
                    # A running Manual service can stop, pauses when dark, and Save really restarts it.
                    services.row={'mode':'manual','active':'active'};indicator.awake=lambda:False
                    page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.locator('.voice-state')).to_have_text('Paused');expect(view).to_contain_text('display is asleep or is not reporting')
                    expect(view.get_by_role('button',name='Stop Hey Lumen',exact=True)).to_be_enabled()
                    page.screenshot(path=str(args.out/('voice-paused-%s.png'%width)),full_page=True)
                    indicator.awake=lambda:True
                    expect(view.locator('.voice-state')).to_contain_text('Waiting for',timeout=7000)
                    view.get_by_label('Agent address (voice bridge)').fill('http://192.168.1.60:8790/utterance')
                    view.get_by_role('button',name='Save and restart',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Save and restart',exact=True).click()
                    expect(dialog).to_be_hidden();expect(page.locator('.voice-result')).to_contain_text('Hey Lumen settings saved.')
                    assert [c for c in services.calls if c['op']!='status'][-1]['op']=='restart',services.calls
                    assert services.row['mode']=='manual'
                    view.get_by_role('button',name='Stop Hey Lumen',exact=True).click();expect(view.locator('.voice-state')).to_contain_text('Off')
                    # A partial status body must not crash the view or claim Off.
                    def incomplete(route):
                        response=route.fetch();value=response.json();value.pop('service',None);route.fulfill(response=response,json=value)
                    page.route('**/owner/voice',incomplete);page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.locator('.voice-state')).to_contain_text('Not checked');expect(view.get_by_role('button',name='Turn on Hey Lumen',exact=True)).to_be_disabled()
                    expect(page.get_by_role('button',name='Refresh voice status',exact=True)).to_be_enabled()
                    page.unroute('**/owner/voice');page.get_by_role('button',name='Refresh voice status',exact=True).click();expect(view.locator('.voice-state')).to_contain_text('Off')
                    # A failed start that was cleaned up is never presented as enabled or successful.
                    page.route('**/owner/voice/enable',lambda route:route.fulfill(status=503,json={'error':'service_enable_failed_off'}))
                    view.get_by_role('button',name='Turn on Hey Lumen',exact=True).click()
                    dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Turn on Hey Lumen',exact=True).click()
                    expect(page.locator('.voice-result')).to_contain_text('could not start and has been turned off')
                    expect(view.locator('.voice-state')).to_contain_text('Off');expect(view.get_by_role('button',name='Turn off',exact=True)).to_have_count(0)
                    page.unroute('**/owner/voice/enable')
                    # A live restart loop is an error with a Stop path, not waiting for the glyph.
                    services.row={'mode':'automatic','active':'activating','sub':'auto-restart','result':'signal','runtime_check':{'state':'failed','reason':'illegal-instruction'}}
                    page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.locator('.voice-state')).to_have_text('Not working')
                    expect(page.locator('.voice-result')).to_have_text('')
                    expect(view).to_contain_text('runtime failed its self-check (illegal instruction)')
                    expect(view.get_by_role('button',name='Save and restart',exact=True)).to_be_disabled()
                    assert view.locator('.voice-warning').filter(has_text='runtime failed its self-check').count()==1
                    expect(page.locator('#status')).not_to_contain_text('runtime')
                    assert view.locator('.voice-state .chip').evaluate("e=>getComputedStyle(e).color")=='rgb(255, 107, 91)'  # the danger colour
                    page.screenshot(path=str(args.out / ('voice-runtime-failed-%s.png'%width)),full_page=True)
                    view.get_by_role('button',name='Stop Hey Lumen',exact=True).click();expect(view.locator('.voice-state')).to_contain_text('Off')
                    services.row={'mode':'off','active':'inactive','runtime_check':{'state':'failed','reason':'illegal-instruction'}}
                    page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.get_by_role('button',name='Turn on Hey Lumen',exact=True)).to_be_disabled()
                    expect(view.get_by_role('link',name='Check for software updates',exact=True)).to_have_attribute('href','#updates')
                    services.row={'mode':'off','active':'failed','result':'signal'}
                    page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.locator('.voice-state')).to_contain_text('Off · last start failed')
                    expect(view).not_to_contain_text('Use Stop Hey Lumen')
                    expect(view.get_by_role('button',name='Stop Hey Lumen',exact=True)).to_have_count(0)
                    services.row={'mode':'off','active':'failed','runtime_check':{'state':'failed','reason':'configuration-invalid'}}
                    page.get_by_role('button',name='Refresh voice status',exact=True).click()
                    expect(view.get_by_role('button',name='Turn on Hey Lumen',exact=True)).to_be_enabled()
                    expect(view).to_contain_text('saved wake word settings are invalid')
                    expect(view).not_to_contain_text('software updates')
                    page.screenshot(path=str(args.out / ('voice-off-failed-%s.png'%width)),full_page=True)
                    assert not js, js
                    page.close()
                browser.close()
        finally:
            stop.set()
            worker.join(10)
        assert not errors, errors
    print('Voice HTTPS walkthrough PASS (1120/540/390px, DPR 1/2)')


if __name__ == '__main__':
    main()
