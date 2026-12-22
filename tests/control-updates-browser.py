"""Synthetic HTTPS Updates walkthrough. No host units, PAM, camera or device calls."""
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
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server';sys.path.insert(0,str(BASE))
import runtime as R
class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
class Backend:
    def __init__(self):self.calls=[];self.reset()
    def reset(self):self.phase='idle';self.ticks=0;self.installed='0.4.0-dev.10';self.available='0.4.0-dev.2';self.checked=None
    async def request(self,op):
        self.calls.append(op)
        if op!='status':self.phase='checking'if op=='check'else 'installing';self.ticks=0;return {'job':{'id':'synthetic','phase':'queued'}}
        if self.phase in ('checking','installing'):
            self.ticks+=1
            if self.ticks>=2:
                if self.phase=='checking':self.phase='available';self.available='0.4.0';self.checked=2000000000
                else:self.phase='idle';self.installed='0.4.0'
        running=self.phase in ('checking','installing');newer=self.available=='0.4.0'and self.installed!='0.4.0'
        return {'ui':{'installed':self.installed,'available':self.available,'has_update':newer,'can_install':newer and not running,'can_check':not running,'channel':'https://example.test/ui-stable.json','last_check':self.checked,'install_hours':'02-05','state':self.phase if self.phase!='idle'else 'up-to-date','job':None},'os':{'slot':None,'version':'synthetic','qualified':False,'available':None},'apps':[]}
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory()as folder:
        base=Path(folder);key=base/'key';cert=base/'cert'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
        ready=threading.Event();stop=threading.Event();errors=[];backend=Backend()
        async def serve():
            control=R.Control(base,auth=Auth());runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8'],update_client=backend),access_log=None)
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
                    backend.reset();page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=scale,ignore_https_errors=True)
                    js=[];page.on('pageerror',lambda error:js.append(str(error)));page.goto(origin+'/#updates')
                    page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                    view=page.locator('#view-updates');expect(view).to_contain_text('it will not be downgraded.')
                    expect(view.get_by_role('button',name='Install now',exact=True)).to_be_disabled()
                    expect(view.get_by_role('button',name='OS update unavailable')).to_be_disabled()
                    view.get_by_role('button',name='Check now',exact=True).click();expect(view.get_by_role('button',name='Install now',exact=True)).to_be_enabled(timeout=8000)
                    expect(view).to_contain_text('Update available')
                    page.screenshot(path=str(args.out/('updates-available-%s-dpr%s.png'%(width,scale))),full_page=True)
                    view.get_by_role('button',name='Install now',exact=True).click();expect(view).to_contain_text('Installing and checking the display')
                    expect(view.get_by_role('button',name='Install now',exact=True)).to_be_disabled()
                    expect(view.locator('.upd-state')).to_have_text('Up to date',timeout=8000)
                    page.reload();expect(view).to_be_visible();expect(view).to_contain_text('0.4.0')
                    page.route('**/owner/updates',lambda r:r.fulfill(status=503,json={'error':'update_unavailable'}))
                    view.get_by_role('button',name='Refresh status',exact=True).click();expect(view.locator('.upd-feedback')).to_contain_text('unavailable')
                    expect(view.get_by_role('button',name='Check now',exact=True)).to_be_disabled()
                    page.screenshot(path=str(args.out/('updates-unavailable-%s-dpr%s.png'%(width,scale))),full_page=True)
                    page.unroute('**/owner/updates');view.get_by_role('button',name='Refresh status',exact=True).click();expect(view.get_by_role('button',name='Check now',exact=True)).to_be_enabled()
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
                    assert not js,js;page.close()
                browser.close()
        finally:stop.set();worker.join(10)
        assert not errors,errors
    print('Updates HTTPS walkthrough PASS (1120/540/390px, DPR 1/2)')
if __name__=='__main__':main()
