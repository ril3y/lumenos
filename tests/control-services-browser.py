"""Synthetic HTTPS Services walkthrough. No host units, PAM, camera or device calls."""
import argparse
import asyncio
import importlib.util
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from aiohttp import web
from playwright.sync_api import sync_playwright,expect
from owner_fit import fits,shoot
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server';sys.path.insert(0,str(BASE))
import runtime as R
class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
class Backend:
    def __init__(self):self.calls=[];self.mode={};self.running={};self.delay=0.;self.boot_mismatch=True;self.blocked=[]
    def entries(self):return {p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')}
    async def request(self,value):
        if value['op']=='status'and self.delay:
            delay=self.delay;self.delay=0.;await asyncio.sleep(delay)
        self.calls.append(value.copy());id=value['id'];mode=self.mode.get(id,'off');active=self.running.get(id,False)
        if value['op']=='mode':
            mode=value['mode'];self.mode[id]=mode
            if id=='presence-cam':self.boot_mismatch=False
            if mode=='automatic':active=True
            if mode=='off':active=False
        if value['op']in ('start','restart'):active=True
        if value['op']=='stop':active=False
        self.running[id]=active
        return {**self.entries()[id],'mode':mode,'active':'active'if active else 'inactive','sub':'running'if active else 'dead','available':True,'enabled':'enabled'if mode=='automatic'or(id=='presence-cam'and self.boot_mismatch)else 'disabled','requires_ok':mode!='off','since':'','inconsistent':id=='presence-cam'and self.boot_mismatch,'privacy_blocked':[x for x in self.blocked if x in self.entries()[id]['uses']]}
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory()as folder:
        base=Path(folder);key=base/'key';cert=base/'cert'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
        ready=threading.Event();stop=threading.Event();errors=[];backend=Backend();held={}
        async def serve():
            control=R.Control(base,auth=Auth());held['control']=control;runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8'],service_client=backend),access_log=None)
            await runner.setup();await web.SockSite(runner,sock,ssl_context=ctx).start();ready.set()
            try:
                while not stop.is_set():await asyncio.sleep(.05)
            finally:await runner.cleanup();control.close()
        def thread():
            try:asyncio.run(serve())
            except BaseException as error:errors.append(error);ready.set()
        worker=threading.Thread(target=thread);worker.start();assert ready.wait(5)
        try:
            assert not errors,errors
            with sync_playwright()as playwright:
                browser=playwright.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                for width,height,scale in [(1120,860,1),(540,960,2),(390,844,2)]:
                    held['control'].peer_buckets.clear();held['control'].buckets.clear();held['control'].login_failures=0  # fresh rate budgets per viewport (test-only reset)
                    backend.mode.clear();backend.running.clear();backend.calls.clear();backend.delay=2.;backend.boot_mismatch=True;backend.blocked=[];page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=scale,ignore_https_errors=True)
                    js=[];page.on('pageerror',lambda error:js.append(str(error)));page.goto(origin+'/#services')
                    page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                    expect(page.locator('.svc-result')).to_have_text('Checking services…')
                    expect(page.get_by_role('button',name='Refresh services',exact=True)).to_be_disabled()
                    page.screenshot(path=str(args.out/('services-loading-%s-dpr%s.png'%(width,scale))),full_page=True)
                    motion=page.locator('.svc-row').filter(has=page.get_by_role('heading',name='Motion & presence',exact=True))
                    modes=motion.get_by_role('group',name='Start mode for Motion & presence',exact=True);dialog=page.locator('dialog.pw-confirm')
                    expect(motion).to_contain_text('Set to start at boot but switched off here.')
                    expect(motion.get_by_role('button',name='Turn off at boot',exact=True)).to_be_enabled()
                    expect(motion.get_by_role('button',name='Start',exact=True)).to_be_hidden()
                    for m in ('Off','Manual','Automatic'):expect(modes.get_by_role('button',name=m,exact=True)).to_have_attribute('aria-pressed','false')  # boot-enabled but switched off: nothing truly selected
                    assert page.locator('#view-services input[type=password]').count()==0
                    modes.get_by_role('button',name='Automatic',exact=True).click();expect(dialog).to_be_visible()
                    expect(dialog).to_contain_text('Motion & presence will use the camera');dialog.get_by_role('button',name='Cancel',exact=True).click();expect(dialog).to_be_hidden()
                    assert not any(c.get('mode')=='automatic' for c in backend.calls)
                    modes.get_by_role('button',name='Automatic',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('wrong');dialog.get_by_role('button',name='Turn on',exact=True).click()
                    expect(dialog).to_be_visible();expect(dialog).to_contain_text('Password not confirmed')
                    if True:  # wrong password, then Cancel or Escape, must restore every control
                        for close in ('cancel','escape'):
                            if close=='cancel':dialog.get_by_role('button',name='Cancel',exact=True).click()
                            else:page.keyboard.press('Escape')
                            expect(dialog).to_be_hidden();expect(page.get_by_role('button',name='Refresh services',exact=True)).to_be_enabled()
                            expect(modes.get_by_role('button',name='Off',exact=True)).to_be_enabled();expect(modes.get_by_role('button',name='Automatic',exact=True)).to_be_enabled()
                            expect(motion.get_by_role('button',name='Turn off at boot',exact=True)).to_be_enabled();expect(page.locator('.svc-result')).to_have_text('Change cancelled. Nothing was changed.')
                            modes.get_by_role('button',name='Automatic',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('wrong');dialog.get_by_role('button',name='Turn on',exact=True).click();expect(dialog).to_contain_text('Password not confirmed')
                    dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Turn on',exact=True).click();expect(dialog).to_be_hidden()
                    expect(motion.locator('.svc-state')).to_have_text('Running');expect(modes.get_by_role('button',name='Automatic',exact=True)).to_have_attribute('aria-pressed','true');expect(motion.get_by_role('button',name='Stop',exact=True)).to_be_enabled()
                    page.screenshot(path=str(args.out/('services-running-%s-dpr%s.png'%(width,scale))),full_page=True)
                    if width==1120:fits(page,'services');shoot(page,args.out,'services')  # one screen on laptops; tiles at 1440, 1120 and 390
                    motion.get_by_role('button',name='Stop',exact=True).click();expect(motion.locator('.svc-state')).to_have_text('Stopped');expect(dialog).to_be_hidden()
                    motion.get_by_role('button',name='Start',exact=True).click();expect(dialog).to_be_visible();expect(dialog.get_by_role('button',name='Start',exact=True)).to_be_visible();page.keyboard.press('Escape');expect(dialog).to_be_hidden();expect(motion.locator('.svc-state')).to_have_text('Stopped')
                    modes.get_by_role('button',name='Off',exact=True).click();expect(dialog).to_be_hidden();expect(motion.locator('.svc-state')).to_have_text('Stopped');expect(motion.get_by_role('button',name='Start',exact=True)).to_be_hidden()
                    motion.locator('summary').click();expect(motion.locator('details')).to_have_attribute('open','')
                    page.get_by_role('button',name='Refresh services',exact=True).click();expect(page.locator('.svc-result')).to_contain_text('Checked');expect(motion.locator('details')).to_have_attribute('open','')
                    motion.locator('summary').click();expect(motion.locator('details')).not_to_have_attribute('open','')
                    page.reload();expect(page.locator('#owner')).to_be_visible();expect(motion).to_be_visible()
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
                    page.screenshot(path=str(args.out/('services-off-%s-dpr%s.png'%(width,scale))),full_page=True)
                    backend.boot_mismatch=True;backend.blocked=['camera'];page.get_by_role('button',name='Refresh services',exact=True).click()
                    expect(motion).to_contain_text('Allow camera access first to use it.')
                    expect(modes.get_by_role('button',name='Automatic',exact=True)).to_be_disabled();expect(modes.get_by_role('button',name='Off',exact=True)).to_be_enabled()
                    if True:
                        (motion.get_by_role('button',name='Turn off at boot',exact=True) if width!=540 else modes.get_by_role('button',name='Off',exact=True)).click();expect(dialog).to_be_hidden();expect(motion).to_contain_text('Camera access is off.')
                    page.screenshot(path=str(args.out/('services-boot-off-%s-dpr%s.png'%(width,scale))),full_page=True)
                    page.route('**/owner/services',lambda route:route.fulfill(status=503,json={'error':'service_unavailable'}))
                    page.get_by_role('button',name='Refresh services',exact=True).click()
                    expect(page.locator('.svc-result')).to_contain_text('Controls stay unavailable until the status is checked.')
                    expect(motion.locator('.svc-state')).to_have_text('Not checked')
                    assert all(b.is_disabled()for b in page.locator('.svc-row button').all())
                    expect(page.get_by_role('button',name='Refresh services',exact=True)).to_be_enabled()
                    page.unroute('**/owner/services')
                    expect(page.locator('.svc-result')).to_contain_text('Checked',timeout=7000)
                    expect(page.locator('.svc-result')).not_to_contain_text('unavailable')
                    expect(motion.locator('.svc-state')).to_have_text('Stopped')
                    # No shipped service conflicts today (lumenos-motion retired). The client's one-detector rule is still
                    # exercised by injecting a rival row into the real status response and answering the enable with 409.
                    import json as _json;posted=[]
                    def inject(route):
                        resp=route.fetch(headers={**route.request.headers,'origin':origin});data=resp.json();assert 'services' in data,(resp.status,data);me=[r for r in data['services'] if r['id']=='presence-cam'][0]
                        rival={1120:{'mode':'manual','active':'inactive','enabled':'disabled'},540:{'mode':'off','active':'activating','enabled':'disabled'},390:{'mode':'off','active':'inactive','enabled':'enabled-runtime'}}[width]
                        me['conflicts']=['app-test-feeder'];data['services'].append({**me,'id':'app-test-feeder','name':'Test feeder','unit':'lumenos-app-test-feeder.service',**rival,'conflicts':['presence-cam'],'inconsistent':False,'requires_ok':True})
                        route.fulfill(json=data)
                    backend.blocked=[];page.route('**/owner/services',inject);page.get_by_role('button',name='Refresh services',exact=True).click();expect(page.locator('.svc-result')).to_contain_text('Checked')
                    page.route('**/owner/services/presence-cam',lambda route:route.fulfill(status=409,json={'error':'service_conflict'}))
                    page.route('**/owner/services/app-test-feeder',lambda route:(posted.append(_json.loads(route.request.post_data)),route.fulfill(json={}))[-1])
                    modes.get_by_role('button',name='Automatic',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Turn on',exact=True).click()
                    expect(page.locator('.svc-result')).to_contain_text('Test feeder')
                    expect(page.locator('.svc-result').get_by_role('button',name='Turn off Test feeder',exact=True)).to_be_visible()
                    page.locator('.svc-result').get_by_role('button',name='Turn off Test feeder',exact=True).click();expect(dialog).to_be_hidden()
                    expect.poll(lambda:posted) if hasattr(expect,'poll') else page.wait_for_timeout(800)
                    assert posted==[{'mode':'off'}],posted
                    page.route('**/owner/services',lambda route:route.fulfill(status=503,json={'error':'service_unavailable'}))
                    modes.get_by_role('button',name='Automatic',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Turn on',exact=True).click()
                    expect(page.locator('.svc-result')).to_contain_text('Status could not be refreshed')
                    expect(page.locator('.svc-result').get_by_role('button',name='Turn off Test feeder',exact=True)).to_have_count(0)
                    page.unroute('**/owner/services/presence-cam');page.unroute('**/owner/services/app-test-feeder');page.unroute('**/owner/services')
                    assert not js,js;page.close()
                browser.close()
        finally:stop.set();worker.join(10)
        assert not errors,errors
    print('Services HTTPS walkthrough PASS (1120/540/390px, DPR 1/2)')
if __name__=='__main__':main()
