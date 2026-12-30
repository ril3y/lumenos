"""Synthetic HTTPS motion truth, expiry and navigation cancellation. No sensors/systemd."""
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
import owner_fit
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server'
sys.path.insert(0,str(BASE));import runtime as R

class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
class Backend:
    def __init__(self):self.active=True;self.delay=0.;self.calls=0
    def entries(self):return {p.stem:json.loads(p.read_text())for p in (BASE/'services').glob('*.json')}
    async def request(self,value):
        self.calls+=1;active=self.active;delay=self.delay;self.delay=0.
        if delay:await asyncio.sleep(delay)
        return {**self.entries()[value['id']],'mode':'automatic'if active else 'off','active':'active'if active else 'inactive','sub':'running'if active else 'dead','available':True,'enabled':'enabled'if active else 'disabled','requires_ok':active,'inconsistent':False,'privacy_blocked':[]}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    backend=Backend();evidence={'status':'fresh','reading_age_s':.05,'motion_age_s':3.}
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
                    backend.active=True;evidence.update(status='fresh',reading_age_s=.05,motion_age_s=3.)
                    page=browser.new_page(viewport={'width':width,'height':900},ignore_https_errors=True)
                    js=[];page.on('pageerror',lambda error:js.append(str(error)))
                    page.goto(origin+'/#schedule/motion');page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                    status=page.locator('.fe-motion-status .fe-sensor');refresh=page.get_by_role('button',name='Refresh motion status',exact=True)
                    expect(status).to_contain_text('Running · motion signal 3 s ago')
                    expect(page.locator('.fe-motion-status .fe-dot')).to_have_attribute('data-state','fresh')
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
                    page.screenshot(path=str(args.out/f'motion-fresh-{width}.png'),full_page=True)
                    if width==1120:owner_fit.fits(page,'motion');owner_fit.shoot(page,args.out,'motion')
                    backend.active=False;refresh.click();expect(status).to_have_text('Off — turn it on in Services.')
                    backend.active=True;evidence.update(status='stale',reading_age_s=12.,motion_age_s=None)
                    refresh.click();expect(status).to_have_text('Running, but no readings for 12 s.')
                    page.route('**/owner/services/presence-cam/observations',lambda route:route.fulfill(status=503,json={'error':'service_unavailable'}))
                    refresh.click();expect(status).to_contain_text('Status not confirmed.')
                    expect(refresh).to_be_enabled();page.unroute('**/owner/services/presence-cam/observations')
                    # A late old running reply must not overwrite the new Off after navigation.
                    evidence.update(status='fresh',reading_age_s=.05,motion_age_s=3.)
                    # Hold the already-received HTTP result, rather than the shared root
                    # read: concurrent tabs intentionally coalesce root status work.
                    page.evaluate("""() => {const fetch=window.fetch;window.__heldMotion=false;
                      window.fetch=async(...args)=>{const reply=await fetch(...args);
                        if(String(args[0]).includes('/observations')&&!window.__heldMotion){
                          window.__heldMotion=true;await new Promise(r=>setTimeout(r,4500));}
                        return reply;};}""")
                    refresh.click();page.wait_for_function('window.__heldMotion')
                    page.evaluate("location.hash='#mirror'");page.wait_for_timeout(3100);backend.active=False
                    page.evaluate("location.hash='#schedule/motion'");expect(status).to_have_text('Off — turn it on in Services.')
                    page.wait_for_timeout(1800);expect(status).to_have_text('Off — turn it on in Services.')
                    page.evaluate("location.hash='#mirror'");page.wait_for_timeout(200);calls=backend.calls
                    page.wait_for_timeout(2400);assert backend.calls==calls,'hidden Motion view kept polling'
                    # A fresh claim expires locally even when the next response stalls.
                    page.evaluate("location.hash='#schedule/motion'");backend.active=True;refresh.click()
                    expect(status).to_contain_text('Running · motion signal')
                    backend.delay=7.
                    expect(status).to_contain_text('Status is out of date.',timeout=11000)
                    page.evaluate("location.hash='#mirror'")
                    assert not js,js
                    page.close()
                browser.close()
        finally:stop.set();worker.join(10)
        assert not errors,errors
    print('PASS motion evidence, errors, local expiry, late reply and hidden polling at desktop/phone')
if __name__=='__main__':main()
