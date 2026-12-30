"""Synthetic HTTPS power prerequisites. Never runs a service or opens a sensor."""
import argparse
import asyncio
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
from owner_nav import tab
import owner_fit
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
sys.path.insert(0,str(BASE));import runtime as R

class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
class Backend:
    def __init__(self):self.modes={'dim':'off','presence-cam':'off'};self.calls=[];self.blocked=False;self.stall=False
    def entries(self):return {p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')}
    def row(self,id):
        mode=self.modes.get(id,'off')
        return {**self.entries()[id],'mode':mode,'active':'active'if mode=='automatic'else'inactive','sub':'running'if mode=='automatic'else'dead','available':True,'enabled':'enabled'if mode=='automatic'else'disabled','requires_ok':mode!='off','configured':True,'inconsistent':False,'privacy_blocked':['camera']if id=='presence-cam'and self.blocked else[]}
    async def request(self,value):
        if value['op']=='display-settings':return {'idleSleepSec':60,'requested_idle':60,'token':'a'*64,'error':None,'service':self.row('dim'),'presence_service':self.row('presence-cam')}
        if value['op']=='mode':
            assert value['id']=='dim','the prerequisite view must never start a sensor'
            self.calls.append(value)
            if self.stall:
                while self.stall:await asyncio.sleep(.01)
                raise OSError('synthetic lost helper reply')
            self.modes['dim']=value['mode']
        return self.row(value['id'])

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    backend=Backend();evidence={'status':'unavailable','reading_age_s':None,'motion_age_s':None}
    with tempfile.TemporaryDirectory()as folder:
        root=Path(folder);key=root/'key';cert=root/'cert'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
        ready=threading.Event();stop=threading.Event();errors=[]
        async def serve():
            control=R.Control(root,auth=Auth(),utc=lambda:2000000000.)
            runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8'],service_client=backend,motion_reader=lambda:dict(evidence)),access_log=None)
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
            with sync_playwright()as p:
                browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                for width in (1120,390):
                    backend.modes={'dim':'off','presence-cam':'off'};backend.calls=[];backend.blocked=False;evidence.update(status='unavailable',reading_age_s=None,motion_age_s=None)
                    page=browser.new_page(viewport={'width':width,'height':900},ignore_https_errors=True);js=[];page.on('pageerror',lambda e:js.append(str(e)))
                    page.goto(origin+'/#schedules');page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                    page.locator('#fe-sleep-on').check();power=page.locator('#view-schedules .display-power')
                    expect(power).to_contain_text('Backlight control is off, so the screen stays lit while the face sleeps.')
                    expect(power).to_contain_text('Wake on motion needs fresh Motion & presence readings, even when backlight control is off.')
                    backend.blocked=True
                    page.get_by_label('Wake when someone is in front',exact=True).check()
                    expect(power.get_by_role('link',name='Allow camera access',exact=True)).to_have_attribute('href','#privacy',timeout=7000)
                    page.screenshot(path=str(args.out/f'sleep-dim-off-camera-blocked-{width}.png'),full_page=True)
                    backend.blocked=False

                    expect(power.get_by_role('button',name='Turn on backlight control',exact=True)).to_be_enabled();assert backend.calls==[]
                    page.screenshot(path=str(args.out/f'sleep-dim-off-{width}.png'),full_page=True)
                    if width==1120:owner_fit.fits(page,'schedules');owner_fit.shoot(page,args.out,'schedules')
                    if width==1120:
                        # A lost mutation reply is bounded and is never automatically replayed.
                        backend.stall=True;page.clock.install()
                        power.get_by_role('button',name='Turn on backlight control',exact=True).click();page.wait_for_timeout(100);assert len(backend.calls)==1
                        page.clock.run_for(60001)
                        expect(power).to_contain_text('The Mirror took too long to reply');assert len(backend.calls)==1 and backend.modes['dim']=='off'
                        backend.stall=False;page.clock.resume()
                        expect(power.get_by_role('button',name='Turn on backlight control',exact=True)).to_be_enabled(timeout=7000)
                    attempts=len(backend.calls)
                    page.route('**/owner/services/dim',lambda r:r.fulfill(status=503,json={'error':'opaque_build_internal_error'}));page.route('**/owner/display',lambda r:r.fulfill(status=503,json={'error':'service_unavailable'}));power.get_by_role('button',name='Turn on backlight control',exact=True).click()
                    expect(power).to_contain_text('Backlight status is not confirmed');expect(power).to_contain_text('The Mirror did not confirm this request');expect(power).not_to_contain_text('opaque_build_internal_error')
                    assert len(backend.calls)==attempts;page.unroute('**/owner/services/dim');page.unroute('**/owner/display')
                    expect(power.get_by_role('button',name='Turn on backlight control',exact=True)).to_be_enabled(timeout=7000)
                    power.get_by_role('button',name='Turn on backlight control',exact=True).click();expect(power).to_contain_text('Last request: Backlight control is running.')
                    expect(power.get_by_role('link',name='Turn on Motion & presence',exact=True)).to_have_attribute('href','#system')
                    assert len(backend.calls)==attempts+1 and all(c['id']=='dim'for c in backend.calls);assert page.locator('dialog[open]').count()==0
                    backend.blocked=True
                    expect(power.get_by_role('link',name='Allow camera access',exact=True)).to_have_attribute('href','#privacy',timeout=7000)
                    page.screenshot(path=str(args.out/f'sleep-presence-blocked-{width}.png'),full_page=True)
                    backend.blocked=False;backend.modes['presence-cam']='automatic';evidence.update(status='fresh',reading_age_s=.05,motion_age_s=3.)
                    expect(power.locator('.power-warning')).to_have_count(0,timeout=7000)
                    tab(page,'System','Services');dim=page.locator('.svc-row[data-id="dim"]')
                    evidence.update(status='unavailable',reading_age_s=None,motion_age_s=None)
                    expect(dim).to_contain_text('No fresh presence readings',timeout=7000)
                    assert len(backend.calls)==attempts+1,'a warning silently changed a service'
                    assert not js,js;page.close()
                browser.close()
        finally:stop.set();worker.join(10)
        assert not errors,errors
    print('PASS explicit dim start, no implicit start, truthful failure, missing/blocked/fresh presence and Services warning at desktop/phone')
if __name__=='__main__':main()
