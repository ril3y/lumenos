"""Local synthetic HTTPS owner-site walkthrough. Never calls PAM or a device."""
import asyncio
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from aiohttp import web
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
import runtime as R
class FakeAuth:
    async def check(self,password=None):return 'synthetic' if password in (None,'synthetic-password') else None
with tempfile.TemporaryDirectory()as folder:
    base=Path(folder);key=base/'key.pem';cert=base/'cert.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
    sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
    ready=threading.Event();stop=threading.Event();failures=[]
    async def serve():
        control=R.Control(base,auth=FakeAuth());control.certificate_sha256='synthetic-test-fingerprint'
        runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8']),access_log=None)
        await runner.setup();await web.SockSite(runner,sock,ssl_context=ctx).start();ready.set()
        try:
            while not stop.is_set():await asyncio.sleep(.05)
        finally:await runner.cleanup();control.close()
    def thread():
        try:asyncio.run(serve())
        except BaseException as error:failures.append(error);ready.set()
    worker=threading.Thread(target=thread);worker.start();ready.wait(5)
    try:
        assert not failures,failures
        out=ROOT/'services/lumenos-control/evidence';out.mkdir(exist_ok=True)
        with sync_playwright()as p:
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            for width,height,scale in [(1120,860,1),(540,960,2)]:
                page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=scale,ignore_https_errors=True)
                errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(origin);page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                page.wait_for_selector('#owner:not([hidden])')
                page.reload();page.wait_for_selector('#owner:not([hidden])')
                expect(page.locator('#login')).to_be_hidden()
                expect(page.locator('#view-home')).to_be_visible();expect(page.locator('#face-state')).to_be_visible()
                expect(page.locator('.rail nav a[data-view="face"]')).to_have_count(1);expect(page.get_by_role('link',name='Face',exact=True)).to_have_attribute('href','#face')
                page.get_by_role('link',name='Agents',exact=True).click()
                page.get_by_label('Key name').fill('Sample agent');page.get_by_label('Confirm Mirror password',exact=True).fill('synthetic-password')
                page.get_by_role('button',name='Create key',exact=True).click();page.wait_for_selector('#secret:not([hidden])')
                assert page.locator('#qr svg').count()==1
                secret=page.locator('#key').inner_text();assert len(secret)==43
                import json
                setup=json.loads(page.locator('#agent-setup').input_value())
                assert setup['base_url']==origin and setup['skill_url']==origin+'/agent/skill.md'
                assert setup['openapi_url']==origin+'/openapi.json'
                assert setup['certificate_sha256']=='synthetic-test-fingerprint'
                assert setup['mcp_client_config']['token_file'].startswith('/')
                assert secret not in page.locator('#agent-setup').input_value()
                public=page.request.get(origin+'/agent/skill.md');assert public.status==200
                assert secret not in public.text()
                assert page.get_by_role('button',name='Copy agent setup',exact=True).is_visible()
                page.context.grant_permissions(['clipboard-read','clipboard-write'],origin=origin)
                page.get_by_role('button',name='Copy agent setup',exact=True).click()
                expect(page.locator('#status')).to_contain_text('Agent setup copied')
                copied=page.evaluate('navigator.clipboard.readText()')
                assert copied==page.locator('#agent-setup').input_value() and secret not in copied
                page.get_by_role('button',name='I saved it — hide key').click();assert page.locator('#key').inner_text()==''
                page.reload();page.wait_for_selector('#owner:not([hidden])')
                expect(page.locator('#login')).to_be_hidden()
                assert page.locator('#key').inner_text()==''
                page.get_by_role('link',name='Display',exact=True).click()
                page.get_by_label('Text size',exact=True).select_option('1.5');page.get_by_label('Temperature units').select_option('C');page.get_by_role('button',name='Save settings').click();expect(page.get_by_role('button',name='Save settings')).to_be_enabled()
                expect(page.get_by_label('Text size',exact=True)).to_have_value('1.5')
                assert page.locator('html').evaluate('(el)=>el.scrollWidth<=innerWidth')
                page.evaluate('document.fonts.ready.then(()=>true)');assert page.evaluate("document.fonts.check('16px Manrope')")
                for view in ['Home','Display','Agents','Connect']:
                    page.get_by_role('link',name=view,exact=True).click();page.wait_for_timeout(450)
                    assert page.locator('html').evaluate('(el)=>el.scrollWidth<=innerWidth'),view
                    page.screenshot(path=str(out/f'owner-{view.lower()}-{width}x{height}-dpr{scale}.png'),full_page=True)
                page.get_by_role('link',name='Agents',exact=True).click()
                page.locator('#keys li').last.get_by_role('textbox').fill('synthetic-password')
                page.locator('#keys li').last.get_by_role('button',name='Revoke').click();expect(page.locator('#keys li')).to_have_count(0)
                page.get_by_role('button',name='Sign out',exact=True).click();expect(page.locator('#owner')).to_be_hidden()
                assert not errors,errors
                page.close()
            browser.close()
        print('Owner browser walkthrough PASS: login, create/QR/hide, settings, revoke, logout, public skill, secret-free setup copy and reload/resume at 2 viewports')
    finally:stop.set();worker.join(5)
    assert not failures,failures
