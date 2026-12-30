"""Synthetic HTTPS Privacy walkthrough. No host units, PAM, camera or device calls."""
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
from owner_nav import section
from owner_fit import fits,shoot
ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server';sys.path.insert(0,str(BASE))
import runtime as R
class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
class Backend:
    def __init__(self):self.calls=[];self.allowed={'camera':False,'microphone':False};self.gain=50;self.camera_active=True
    async def request(self,v):
        self.calls.append(v.copy())
        if v['op']=='set':
            self.allowed[v['sensor']]=v['allowed']
            if v['sensor']=='camera'and not v['allowed']:self.camera_active=False
        if v['op']=='gain':self.gain=v['percent']
        return {sensor:{'allowed':self.allowed[sensor],'in_use_now':sensor=='camera'and self.camera_active,'hardware_verified':False,'activity_unknown':False,
            'services':[{'name':'Motion sensor'if sensor=='camera'else 'Wake word','active':'inactive','available':True,'privacy_blocked':[]if self.allowed[sensor]else [sensor]}],
            'brokers':[{'unit':'camhub.service','active':'active','available':True}]if sensor=='camera'and self.camera_active else [],**({'gain':{'available':True,'percent':self.gain},'meter':{'available':False,'reason':'protected-indicator-not-ready'}}if sensor=='microphone'else {})}for sensor in ('camera','microphone')}
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory()as folder:
        base=Path(folder);key=base/'key';cert=base/'cert'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
        ready=threading.Event();stop=threading.Event();errors=[];backend=Backend();clock=[1000.]
        async def serve():
            control=R.Control(base,auth=Auth(),clock=lambda:clock[0]);runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8'],privacy_client=backend),access_log=None)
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
                    clock[0]+=600  # each viewport starts with a refilled owner-password budget (6 per 5 min)
                    clock[0]+=61;backend.allowed={'camera':False,'microphone':False};backend.gain=50;backend.camera_active=True;page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=scale,ignore_https_errors=True)
                    js=[];page.on('pageerror',lambda error:js.append(str(error)));page.goto(origin+'/#privacy')
                    page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                    camera=page.locator('[data-sensor="camera"]');mic=page.locator('[data-sensor="microphone"]')
                    expect(camera.get_by_role('button',name='Stop camera users',exact=True)).to_be_enabled()
                    expect(camera.locator('.privacy-usage')).to_contain_text('Camera software is still running')
                    expect(camera.get_by_role('button',name='Block camera',exact=True)).to_have_attribute('aria-pressed','true')
                    expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_have_attribute('aria-pressed','false')
                    page.screenshot(path=str(args.out/('privacy-camera-users-%s-dpr%s.png'%(width,scale))),full_page=True)
                    if width==1120:fits(page,'privacy camera users');shoot(page,args.out,'privacy-camera-users')
                    camera.get_by_role('button',name='Stop camera users',exact=True).click()
                    expect(camera.locator('.privacy-usage')).to_contain_text('No camera service is running');expect(page.get_by_role('button',name='Refresh privacy status',exact=True)).to_be_enabled()
                    expect(camera.locator('.privacy-state')).to_contain_text('is off for Mirror services')
                    assert page.locator('#status').evaluate("e=>e.getBoundingClientRect().top >= document.querySelector('.content').getBoundingClientRect().bottom"), 'status overlaps controls'
                    if width==1120:
                        # A change by another owner arrives without Refresh. Selection is state, not the next action.
                        backend.allowed['camera']=True
                        expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_have_attribute('aria-pressed','true',timeout=7000)
                        page.screenshot(path=str(args.out/'privacy-allowed-live-1120.png'),full_page=True)
                        backend.allowed['camera']=False
                        expect(camera.get_by_role('button',name='Block camera',exact=True)).to_have_attribute('aria-pressed','true',timeout=7000)
                        reads=[];page.on('request',lambda r:reads.append(r.headers)if r.url.endswith('/owner/privacy')else None)
                        section(page,'Agents');page.wait_for_timeout(200);n=len(reads);page.wait_for_timeout(5500);assert len(reads)==n,'hidden privacy view polled'
                        section(page,'Privacy')
                        expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_be_enabled()
                        page.wait_for_timeout(5500);assert any(r.get('x-lumenos-passive')=='1'for r in reads),'automatic status read extended owner idle'
                    dialog=page.locator('dialog.pw-confirm');assert page.locator('#view-privacy input[type=password]').count()==0
                    camera.get_by_role('button',name='Allow camera',exact=True).click();expect(dialog).to_be_visible();dialog.get_by_role('button',name='Cancel',exact=True).click();expect(dialog).to_be_hidden();expect(camera.locator('.privacy-state')).to_contain_text('is off for Mirror services')
                    camera.get_by_role('button',name='Allow camera',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('wrong');dialog.get_by_role('button',name='Allow camera',exact=True).click();expect(dialog).to_contain_text('Password not confirmed')
                    page.keyboard.press('Escape');expect(dialog).to_be_hidden();expect(page.locator('.privacy-result')).to_contain_text('Change cancelled');expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_be_enabled()
                    refresh=page.get_by_role('button',name='Refresh privacy status',exact=True)
                    for close in ('cancel','escape'):  # rejected password, then cancel while the status read fails
                        camera.get_by_role('button',name='Allow camera',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('wrong');dialog.get_by_role('button',name='Allow camera',exact=True).click();expect(dialog).to_contain_text('Password not confirmed')
                        page.route('**/owner/privacy',lambda route:route.fulfill(status=503,json={'error':'privacy_unavailable'}))
                        if close=='cancel':dialog.get_by_role('button',name='Cancel',exact=True).click()
                        else:page.keyboard.press('Escape')
                        expect(dialog).to_be_hidden();expect(refresh).to_be_enabled();expect(page.locator('.privacy-result')).to_have_text('Privacy controls are unavailable. Refresh to check the actual state before retrying.');expect(page.locator('.privacy-result')).not_to_contain_text('Change cancelled')
                        expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_be_disabled();expect(camera.locator('[aria-pressed=true]')).to_have_count(0);expect(page.locator('.privacy-checked')).to_contain_text('Status not confirmed')
                        page.unroute('**/owner/privacy');refresh.click();expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_be_enabled()
                    camera.get_by_role('button',name='Allow camera',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Allow camera',exact=True).click();expect(dialog).to_be_hidden();expect(camera.locator('.privacy-state')).to_contain_text('is allowed');expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_have_attribute('aria-pressed','true')
                    # a mutation whose reply lacks state, followed by an unavailable status read
                    page.route('**/owner/privacy/camera',lambda route:route.fulfill(status=200,json={}));page.route('**/owner/privacy',lambda route:route.fulfill(status=503,json={'error':'privacy_unavailable'}))
                    camera.get_by_role('button',name='Block camera',exact=True).click();expect(page.locator('.privacy-result')).to_contain_text('Status could not be refreshed');expect(refresh).to_be_enabled();expect(camera.get_by_role('button',name='Block camera',exact=True)).to_be_disabled()
                    page.unroute('**/owner/privacy/camera');page.unroute('**/owner/privacy');refresh.click();expect(camera.locator('.privacy-state')).to_contain_text('is allowed');expect(camera.get_by_role('button',name='Allow camera',exact=True)).to_have_attribute('aria-pressed','true')
                    camera.get_by_role('button',name='Block camera',exact=True).click();expect(camera.locator('.privacy-state')).to_contain_text('is off for Mirror services');expect(page.get_by_role('button',name='Refresh privacy status',exact=True)).to_be_enabled()
                    # Live regression: after several prior dialog uses, microphone Allow must
                    # either send the exact request or show a persistent failure; never silently return.
                    clock[0]+=301
                    page.route('**/owner/privacy/microphone',lambda route:route.fulfill(status=503,json={'error':'privacy_unavailable'}))
                    mic.get_by_role('button',name='Allow microphone',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_label('Mirror password',exact=True).press('Enter')
                    expect(dialog).to_be_hidden();expect(page.locator('.privacy-result')).to_contain_text('Privacy controls are unavailable');expect(mic.locator('.privacy-state')).to_contain_text('is off for Mirror services')
                    page.unroute('**/owner/privacy/microphone')
                    before=len([v for v in backend.calls if v.get('op')=='set'and v.get('sensor')=='microphone'and v.get('allowed')is True])
                    mic.get_by_role('button',name='Allow microphone',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_label('Mirror password',exact=True).press('Enter');expect(dialog).to_be_hidden();expect(mic.locator('.privacy-state')).to_contain_text('is allowed');expect(page.get_by_role('button',name='Refresh privacy status',exact=True)).to_be_enabled()
                    assert len([v for v in backend.calls if v.get('op')=='set'and v.get('sensor')=='microphone'and v.get('allowed')is True])==before+1
                    expect(page.locator('.privacy-result')).to_have_text('Change confirmed.')
                    expect(mic.get_by_role('button',name='Test microphone for 5 seconds')).to_be_disabled()
                    expect(mic).to_contain_text('protected on-screen recording indicator is not ready')
                    mic.get_by_label('Microphone input gain').fill('42');mic.get_by_role('button',name='Save gain',exact=True).click();expect(mic.locator('output')).to_have_text('42%');expect(page.get_by_role('button',name='Refresh privacy status',exact=True)).to_be_enabled()
                    assert any(v=={'op':'gain','percent':42}for v in backend.calls)
                    page.reload();expect(page.locator('#owner')).to_be_visible();expect(mic).to_be_visible()
                    expect(page.locator('.planned')).to_have_count(0)  # no Planned list since Apps shipped
                    assert page.locator('.rail [data-view=system] use').get_attribute('href')=='#i-system'
                    assert page.locator('.rail [data-view=updates] use').get_attribute('href')=='#i-updates'
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
                    # The shown section is marked: the rail link on laptops, the bottom bar's More (Privacy is in its sheet) on phones.
                    tab=page.get_by_role('button',name='More',exact=True) if width<760 else page.locator('.rail [data-view=privacy]')
                    expect(tab).to_have_attribute('data-active','true') if width<760 else expect(tab).to_have_attribute('aria-current','page')
                    # Browser scroll offsets round to device pixels; allow the subpixel border.
                    expect(tab).to_be_in_viewport(ratio=.99)
                    page.screenshot(path=str(args.out/('privacy-%s-dpr%s.png'%(width,scale))),full_page=True)
                    if width==1120:fits(page,'privacy');shoot(page,args.out,'privacy')
                    mic.get_by_role('button',name='Block microphone',exact=True).click();expect(mic.locator('.privacy-state')).to_contain_text('is off for Mirror services')
                    assert not js,js;page.close()
                browser.close()
        finally:stop.set();worker.join(10)
        assert not errors,errors
    print('Privacy HTTPS walkthrough PASS (1120/540/390px, DPR 1/2; one screen at 1440x900 and 1120x860)')
if __name__=='__main__':main()
