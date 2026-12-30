"""Synthetic HTTPS Updates walkthrough. No host units, PAM, network, device or reboot.

A fake root adapter plays both updaters' status documents through a whole run: UI check and
install; on a single-root install the OS tile says updates are not available; on an A/B install
an OS check, install (password dialog), download progress, the restart (lost connection, then a
lost session), the trial and the committed or rolled-back result. Release notes carry markup that
must arrive as text. Root withholds the previous run's document until the new job reports; the OS
tile says admission is not hardware qualification; disabled actions look disabled. The page is one
screen: it never scrolls at 1440x900, 1120x860, 540x960 or 390x844, automatic installs are one
tile and the developer channel sits behind "advanced".
"""
import argparse
import asyncio
import copy
import re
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
BOOT=2000000000
FIELDS=('schema','component','phase','result','current','available','known_bad','notes','installed_notes','components','file','bytes_done','bytes_total','last_error','last_check','phase_started_at','updated_at')
NOTES={'title':'Kernel 6.18.3','items':['Wi-Fi reconnects after sleep','<b>Camera</b> starts faster']}
UI_NOTES={'title':'Calmer clock','items':['Clock face uses less power']}
def doc(component,**fields):
    d=dict.fromkeys(FIELDS);d.update(schema=1,component=component,phase='idle',known_bad=False,components=[],updated_at=BOOT+1,this_boot=True,stale=False,operation='other');d.update(fields);return d
class Auth:
    async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
class Backend:
    def __init__(self):self.calls=[];self.control=None;self.reset('single-root')
    def reset(self,layout,trial_ok=True):
        self.calls=[];self.layout=layout;self.trial_ok=trial_ok;self.ui_phase='idle';self.ticks=0;self.installed='0.4.0-dev.10';self.available='0.4.0-dev.2';self.checked=None
        self.os_phase='idle';self.os_ticks=0;self.os_current='1.0.0';self.os_available=None;self.os_checked=None;self.down=0;self.result=None;self.error=None;self.boot=BOOT
    def ui(self):
        if self.ui_phase in ('checking','installing'):
            self.ticks+=1
            if self.ticks>=2:
                if self.ui_phase=='checking':self.ui_phase='available';self.available='0.4.0';self.checked=BOOT+5
                else:self.ui_phase='idle';self.installed='0.4.0'
        running=self.ui_phase in ('checking','installing');newer=self.available=='0.4.0'and self.installed!='0.4.0';busy=running or self.os_phase in ('checking','downloading','verifying')
        progress=doc('ui',phase={'checking':'checking','installing':'downloading','available':'available'}.get(self.ui_phase,'up_to_date'if self.checked else 'idle'),current=self.installed,available=self.available,
            notes=UI_NOTES if newer or self.ui_phase=='installing' else None,components=[{'name':'ui','from':self.installed,'to':'0.4.0'}]if newer or self.ui_phase=='installing' else [],
            file='lumenos-ui-0.4.0.tar.gz'if self.ui_phase=='installing'else None,bytes_done=1048576 if self.ui_phase=='installing'else None,bytes_total=2621440 if self.ui_phase=='installing'else None,last_check=self.checked)
        return {'installed':self.installed,'available':self.available,'has_update':newer,'can_install':newer and not busy,'can_check':not busy,'channel':'https://example.test/ui-stable.json','last_check':self.checked,'install_hours':'02-05',
            'state':self.ui_phase if self.ui_phase in ('checking','installing','available')else 'busy'if busy else 'up-to-date','job':None,'progress':progress,'progress_withheld':False}
    def os(self):
        if self.layout=='single-root':
            return {'layout':'single-root','admitted':False,'hardware_qualified':False,'reason':'single_root','slot':None,'version':'1.0.0','installed':None,'available':None,'has_update':False,'can_check':False,'can_install':False,'channel':None,'last_check':None,'state':'unavailable','job':None,'progress':None,'progress_withheld':False}
        self.os_ticks+=1;t=self.os_ticks;total=581431296
        if self.os_phase=='checking'and t>=2:self.os_phase='available';self.os_available='1.1.0';self.os_checked=BOOT+10
        elif self.os_phase=='downloading':
            if t>=5:self.os_phase='verifying'
        elif self.os_phase=='verifying'and t>=6:self.os_phase='rebooting';self.result='staged'
        elif self.os_phase=='rebooting'and t>=7 and not self.down:
            self.down=1 # the Mirror goes away: two failed reads, then a fresh boot with no sessions
        elif self.os_phase=='trial'and t>=2:
            if self.trial_ok:self.os_phase='committed';self.result='committed';self.os_current='1.1.0'
            else:self.os_phase='rolled_back';self.result='trial-failed';self.error='trial of 1.1.0 failed its health check; still on 1.0.0'
        phase=self.os_phase;newer=self.os_available=='1.1.0'and self.os_current!='1.1.0'
        parts=[{'name':'kernel','from':'6.18.2-lumenos-ab1','to':'6.18.3-lumenos-ab1'},{'name':'rootfs','from':'1.0.0','to':'1.1.0'},{'name':'ui','from':None,'to':'0.4.0'}]
        transfer=phase in ('downloading','verifying');done=min(total,total*t//5)if transfer else None
        progress=doc('os',phase=phase,result=self.result,current=self.os_current,available=self.os_available,known_bad=phase=='rolled_back',notes=NOTES if self.os_available else None,
            installed_notes=NOTES if phase=='committed'else None,components=parts if self.os_available else [],file='root.img'if transfer else None,bytes_done=done,bytes_total=total if transfer else None,
            last_error=self.error,last_check=self.os_checked,updated_at=self.boot+1)
        state={'checking':'checking','downloading':'installing','verifying':'installing','rebooting':'rebooting','trial':'busy','committed':'committed','rolled_back':'rolled-back'}.get(phase,'available'if newer else 'up-to-date'if self.os_available else 'not-checked')
        busy=phase in ('checking','downloading','verifying','rebooting','trial')or self.ui_phase in ('checking','installing')
        # The install's first read: the job is queued and the only document is the previous run's.
        withheld=phase=='downloading'and t==1
        if withheld:progress=None
        return {'layout':'ab-1','admitted':True,'hardware_qualified':False,'reason':None,'slot':'b'if phase in ('trial','committed')else 'a','version':self.os_current,'installed':self.os_current,'available':self.os_available,'has_update':newer,'can_check':not busy,
            'can_install':newer and not busy and phase not in ('rebooting','trial','rolled_back'),'channel':'https://example.test/image-stable.json','last_check':self.os_checked,'state':state,'job':None,'progress':progress,'progress_withheld':withheld}
    async def request(self,op):
        self.calls.append(op)
        if op=='settings':
            return {'schema':1,'automatic':{'revision':0,'components':{c:{'auto_install':False,'install_hours':'02-05'}for c in ('ui','os')}},
                'developer':{'schema':1,'revision':0,'enabled':False,'components':{'ui':None,'os':None}},
                'fingerprints':{'ui':None,'os':None},'installed_origin':{'ui':None,'os':None}}
        if self.down:
            self.down+=1
            if self.down<=3:raise OSError('the Mirror is restarting')
            # Back up after the restart: a new boot, the trial running, every owner session gone.
            self.down=0;self.boot+=100;self.os_phase='trial';self.os_ticks=0;self.result=None;self.control.sessions.clear()
        if op=='check':self.ui_phase='checking';self.ticks=0
        elif op=='install':self.ui_phase='installing';self.ticks=0
        elif op=='os-check':self.os_phase='checking';self.os_ticks=0
        elif op=='os-install':self.os_phase='downloading';self.os_ticks=0;self.result=None
        if op!='status':return {'job':{'id':'0'*32,'op':op,'phase':'queued','outcome':None}}
        return {'ui':self.ui(),'os':self.os(),'apps':[]}
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory()as folder:
        base=Path(folder);key=base/'key';cert=base/'cert'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
        sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
        ready=threading.Event();stop=threading.Event();errors=[];backend=Backend()
        async def serve():
            control=R.Control(base,auth=Auth());backend.control=control;runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8'],update_client=backend),access_log=None)
            await runner.setup();await web.SockSite(runner,sock,ssl_context=ctx).start();ready.set()
            try:
                while not stop.is_set():await asyncio.sleep(.05)
            finally:await runner.cleanup();control.close()
        def thread():
            try:asyncio.run(serve())
            except BaseException as error:errors.append(error);ready.set()
        worker=threading.Thread(target=thread);worker.start();assert ready.wait(5)
        def fresh():backend.control.peer_buckets.clear();backend.control.buckets.clear();backend.control.login_failures=0  # test-only: refill rate budgets
        def signin(page):form=page.locator('#login');form.get_by_label('Mirror password',exact=True).fill('synthetic-password');form.get_by_role('button',name='Sign in',exact=True).click()
        try:
            assert not errors,errors
            with sync_playwright()as playwright:
                browser=playwright.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
                for width,height,scale in [(1440,900,1),(1120,860,1),(540,960,2),(390,844,2)]:
                    rollback=width==540  # one viewport walks the failed trial, the others the kept one
                    fresh();backend.reset('single-root');page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=scale,ignore_https_errors=True)
                    js=[];page.on('pageerror',lambda error:js.append(str(error)));page.goto(origin+'/#updates');signin(page)
                    view=page.locator('#view-updates');ui=view.locator('[data-component="ui"]');osp=view.locator('[data-component="os"]');dialog=page.locator('dialog.pw-confirm')
                    auto=view.locator('.upd-auto');feedback=view.locator('.upd-feedback').first
                    install=lambda part:part.locator('button.upd-install')
                    look=lambda b:b.evaluate('e=>{const s=getComputedStyle(e);return [s.borderTopStyle,s.backgroundColor,s.cursor,s.opacity]}')
                    def details(part):
                        part.get_by_role('button',name='Details',exact=True).click();sheet=part.locator('dialog.side-sheet');expect(sheet).to_be_visible();return sheet
                    def close(sheet):sheet.get_by_role('button',name='Close',exact=True).click();expect(sheet).to_be_hidden()
                    def fits(state):
                        # One screen, no page scroll: wait out the status toast (it takes its own row), then the
                        # page and the content column must not scroll, and on phones the last tile ends above the bar.
                        expect(page.locator('#status')).to_have_text('',timeout=9000)
                        m=page.evaluate("()=>{const c=document.querySelector('.content');return [document.documentElement.scrollHeight,innerHeight,c.scrollHeight,c.clientHeight]}")
                        assert m[0]<=m[1] and m[2]<=m[3],(state,width,m)
                        bottom=view.locator('.upd-grid').evaluate('e=>e.getBoundingClientRect().bottom')
                        bar=page.locator('.phonebar')
                        edge=bar.evaluate('e=>e.getBoundingClientRect().top')if bar.is_visible()else height
                        assert bottom<=edge,(state,width,bottom,edge)
                    def home_says(text):
                        page.evaluate("location.hash='#home'");expect(page.locator('a.home-tile[href="#updates"]')).to_contain_text(text)
                        page.evaluate("location.hash='#updates'");expect(view).to_be_visible()
                    # One screen, not tabs: both parts, automatic installs and advanced at once.
                    expect(page.get_by_role('tablist')).to_have_count(0)
                    expect(ui.locator('.upd-tile')).to_be_visible();expect(osp.locator('.upd-tile')).to_be_visible();expect(auto).to_be_visible()
                    # Single-root: OS updates are plainly not available on this layout, with no actions and no error.
                    expect(osp.locator('.upd-state')).to_have_text('Not available on this install layout');expect(osp.locator('.upd-tile')).to_contain_text('Single system')
                    expect(osp.get_by_role('button',name='Check now',exact=True)).to_have_count(0);expect(install(osp)).to_have_count(0);expect(feedback).to_be_hidden()
                    sheet=details(osp);expect(sheet).to_contain_text('single-system layout');close(sheet)
                    # The display has a newer build than the channel: nothing to install, and Details says why.
                    expect(ui.locator('.upd-state')).to_have_text('A newer build is installed');expect(install(ui)).to_have_count(0)
                    sheet=details(ui);expect(sheet).to_contain_text('it will not be downgraded.');close(sheet)
                    assert page.locator('#view-updates input[type=password]').count()==0
                    # Automatic installs: two switches (Off) and one shared hours row, both parts using 02-05.
                    switches=auto.get_by_role('switch');expect(switches).to_have_count(2)
                    for name in ('Install mirror software automatically','Install operating system automatically'):expect(auto.get_by_role('switch',name=name)).not_to_be_checked()
                    hours=auto.get_by_role('button',name=re.compile('^Install hours'));expect(hours).to_have_count(1);expect(hours).to_contain_text('02:00 to 05:00')
                    # A switch saves with the password; cancelling changes nothing and the switch stays Off.
                    auto.get_by_role('switch',name='Install operating system automatically').click();expect(dialog).to_contain_text('Changes when the Mirror may install official updates by itself')
                    dialog.get_by_role('button',name='Cancel',exact=True).click();expect(dialog).to_be_hidden()
                    expect(auto.get_by_role('switch',name='Install operating system automatically')).not_to_be_checked();assert 'settings-automatic'not in backend.calls
                    # The hours editor is a small sheet that refuses a typing mistake before any prompt.
                    hours.click();editor=auto.locator('dialog.side-sheet');expect(editor).to_be_visible();expect(editor.get_by_label('Hours',exact=True)).to_have_value('02-05')
                    editor.get_by_label('Hours',exact=True).fill('25-01');expect(editor).to_contain_text('Use two hours from 00 to 23');expect(editor.get_by_role('button',name='Save install hours')).to_be_disabled()
                    close(editor)
                    # Advanced holds the developer channel, its build-server fields and nothing else; a draft survives closing.
                    expect(page.get_by_label('Channel address')).to_have_count(0)
                    view.get_by_role('button',name=re.compile('^advanced')).click();adv=view.locator('dialog.side-sheet[open]');expect(adv).to_contain_text('Developer channel')
                    adv.get_by_role('checkbox',name=re.compile('^Use the developer channel')).check()
                    adv.get_by_role('checkbox',name=re.compile('^Take operating system builds from a build server')).check()
                    for field in ('Channel address','Signing key (public)','Build server certificate (CA)','Certificate fingerprint (SHA-256)'):expect(adv.get_by_label(field)).to_be_visible()
                    close(adv);expect(page.get_by_label('Channel address')).to_be_hidden()
                    view.get_by_role('button',name=re.compile('^advanced')).click();expect(adv.get_by_role('checkbox',name=re.compile('^Use the developer channel'))).to_be_checked()
                    adv.get_by_role('checkbox',name=re.compile('^Use the developer channel')).uncheck();close(adv);assert 'settings-developer'not in backend.calls
                    fits('single-root');page.screenshot(path=str(args.out/('updates-single-root-%s-dpr%s.png'%(width,scale))))
                    # UI: check, see what is updating and the notes, install through the password dialog.
                    ui.get_by_role('button',name='Check now',exact=True).click();expect(install(ui)).to_be_enabled(timeout=8000)
                    expect(install(ui)).to_have_accessible_name(re.compile(r'^install 0\.4\.0'))
                    expect(ui.locator('.upd-state')).to_have_text('0.4.0 available');expect(ui.locator('.upd-offer-notes')).to_have_text('Calmer clock')
                    expect(view.locator('.upd-changes, .upd-notes')).to_have_count(0) # release details live behind Details
                    sheet=details(ui);expect(sheet.locator('.upd-changes')).to_contain_text('Display software');expect(sheet.locator('.upd-changes')).to_contain_text('0.4.0-dev.10 → 0.4.0')
                    expect(sheet.locator('.upd-notes')).to_contain_text('Calmer clock');close(sheet)
                    fits('ui-available');page.screenshot(path=str(args.out/('updates-available-%s-dpr%s.png'%(width,scale))))
                    install(ui).click();expect(dialog).to_be_visible();expect(dialog).to_contain_text('Installs display software 0.4.0')
                    dialog.get_by_role('button',name='Cancel',exact=True).click();expect(dialog).to_be_hidden();expect(feedback).to_contain_text('Install cancelled');assert 'install'not in backend.calls
                    install(ui).click();dialog.get_by_label('Mirror password',exact=True).fill('wrong');dialog.get_by_role('button',name='Install',exact=True).click()
                    expect(dialog).to_contain_text('Password not confirmed');assert 'install'not in backend.calls
                    dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Install',exact=True).click();expect(dialog).to_be_hidden()
                    expect(ui).to_contain_text('Installing and checking the display');expect(ui.locator('.upd-progress')).to_contain_text('1.0 MB of 2.6 MB')
                    expect(ui.locator('.upd-state')).to_have_text('Up to date',timeout=8000);expect(ui.locator('.upd-progress')).to_have_count(0)
                    # Unreadable status: say so and lock, then recover on Refresh.
                    page.route('**/owner/updates',lambda r:r.fulfill(status=503,json={'error':'update_unavailable'}))
                    view.get_by_role('button',name='Refresh status',exact=True).click();expect(feedback).to_contain_text('unavailable')
                    expect(ui.get_by_role('button',name='Check now',exact=True)).to_be_disabled()
                    page.unroute('**/owner/updates');view.get_by_role('button',name='Refresh status',exact=True).click();expect(ui.get_by_role('button',name='Check now',exact=True)).to_be_enabled()
                    # A/B: check, the signed notes and components, then install and follow it through the restart.
                    fresh();backend.reset('ab-1',trial_ok=not rollback);view.get_by_role('button',name='Refresh status',exact=True).click()
                    expect(osp.locator('.upd-state')).to_have_text('Not checked yet')
                    sheet=details(osp);expect(sheet).to_contain_text('A/B · running slot A');close(sheet)
                    for reason in ('updater_missing','updater_mismatch','layout_unverified','boot_check_pending'):
                        blocked={**backend.os(),'admitted':False,'reason':reason,'can_check':False,'can_install':False}
                        page.route('**/owner/updates',lambda r,_request,doc=blocked:r.fulfill(json={'ui':backend.ui(),'os':doc,'apps':[]}))
                        view.get_by_role('button',name='Refresh status',exact=True).click()
                        expect(osp.locator('.upd-state')).to_have_text('Confirming this system boot…'if reason=='boot_check_pending'else 'Not available on this install layout')
                        expect(osp.get_by_role('button',name='Check now',exact=True)).to_have_count(0);expect(install(osp)).to_have_count(0)
                        page.unroute('**/owner/updates')
                    view.get_by_role('button',name='Refresh status',exact=True).click()
                    # Admission (this boot's layout) is not hardware qualification, and the page says so.
                    expect(osp.get_by_test_id('os-qualification')).to_be_visible()
                    expect(osp.get_by_test_id('os-qualification')).to_contain_text('Install only if you can recover')
                    sheet=details(osp);expect(sheet).to_contain_text('Hardware qualification');expect(sheet).to_contain_text('Not recorded')
                    expect(sheet).to_contain_text('no reviewed confirmation of trial-boot writes');close(sheet)
                    fits('os-not-checked');page.screenshot(path=str(args.out/('updates-idle-%s-dpr%s.png'%(width,scale))))
                    osp.get_by_role('button',name='Check now',exact=True).click();expect(install(osp)).to_be_enabled(timeout=8000)
                    expect(install(osp)).to_have_accessible_name(re.compile(r'^install 1\.1\.0'))
                    enabled=look(install(osp));assert enabled[0]!='dashed'and enabled[1]!='rgba(0, 0, 0, 0)'and enabled[2]=='pointer',enabled
                    expect(osp.locator('.upd-state')).to_have_text('1.1.0 available');expect(osp.locator('.upd-offer-notes')).to_have_text('Kernel 6.18.3')
                    expect(osp.locator('.upd-note')).to_contain_text("Restarts once. If the new version doesn't start, the Mirror goes back to 1.0.0 by itself.")
                    expect(osp.locator('.upd-notes')).to_have_count(0) # the tall notes list is behind Details
                    sheet=details(osp);changes=sheet.locator('.upd-changes');expect(changes).to_contain_text('What’s updating')
                    for row in ('Kernel6.18.2-lumenos-ab1 → 6.18.3-lumenos-ab1','System1.0.0 → 1.1.0','Display softwareNot recorded → 0.4.0'):expect(changes).to_contain_text(row,use_inner_text=False)
                    notes=sheet.locator('.upd-notes');expect(notes).to_contain_text('Changes in 1.1.0');expect(notes).to_contain_text('Kernel 6.18.3')
                    expect(notes.locator('ul')).to_be_visible();expect(notes).to_contain_text('<b>Camera</b> starts faster')
                    assert notes.locator('b').count()==0,'notes are text, never markup'
                    close(sheet)
                    fits('os-available');page.screenshot(path=str(args.out/('updates-os-available-%s-dpr%s.png'%(width,scale))))
                    home_says('1.1.0 available')
                    # Blocked by the other updater, an offered install stays in place and reads as disabled.
                    waiting={**backend.ui(),'available':'0.4.1','has_update':True,'can_install':False,'state':'busy'}
                    page.route('**/owner/updates',lambda r,_request,doc=waiting:r.fulfill(json={'ui':doc,'os':backend.os(),'apps':[]}))
                    view.get_by_role('button',name='Refresh status',exact=True).click();expect(install(ui)).to_be_disabled()
                    expect(install(ui)).to_contain_text('Install stays disabled while an updater is running.')
                    assert look(install(ui))==['dashed','rgba(0, 0, 0, 0)','not-allowed','1'],look(install(ui))
                    page.unroute('**/owner/updates');view.get_by_role('button',name='Refresh status',exact=True).click();expect(install(ui)).to_have_count(0)
                    install(osp).click();expect(dialog).to_contain_text('Installs LumenOS 1.1.0');expect(dialog).to_contain_text('rolls back to the current one automatically');expect(dialog).to_contain_text('Install only if you can recover the Mirror with lemonshatter')
                    dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Install and restart',exact=True).click();expect(dialog).to_be_hidden()
                    expect(osp).to_contain_text('Waiting for the system updater’s first report',timeout=4000);expect(osp.locator('.upd-banner')).to_have_count(0)
                    expect(osp.locator('.upd-progress')).to_contain_text('Downloading',timeout=8000);expect(osp.locator('.upd-progress')).to_contain_text('of 581.4 MB')
                    expect(osp.locator('.upd-progress progress')).to_have_attribute('max','581431296')
                    # While its own install runs, the system shows progress, not a second (disabled) install.
                    expect(install(osp)).to_have_count(0)
                    disabled=ui.get_by_role('button',name='Check now',exact=True);expect(disabled).to_be_disabled()
                    # Disabled reads as disabled: no fill, dashed edge, quiet text; enabled buttons stay solid.
                    assert look(disabled)==['dashed','rgba(0, 0, 0, 0)','not-allowed','1'],look(disabled)
                    fits('os-downloading');page.screenshot(path=str(args.out/('updates-os-downloading-%s-dpr%s.png'%(width,scale))))
                    expect(osp.locator('.upd-progress')).to_contain_text('Verifying every file',timeout=8000)
                    expect(osp.locator('.upd-state')).to_have_text('Restarting into the new system…',timeout=8000)
                    expect(feedback).to_contain_text('The Mirror is restarting',timeout=12000)
                    page.screenshot(path=str(args.out/('updates-os-restarting-%s-dpr%s.png'%(width,scale))))
                    expect(page.locator('#login').get_by_label('Mirror password',exact=True)).to_be_visible(timeout=25000);signin(page)  # the restart ended the session
                    if not rollback:
                        expect(osp.locator('.upd-banner[data-tone="ok"]')).to_contain_text('Installed 1.1.0. The new system passed its health check and is kept.',timeout=10000)
                        expect(osp.locator('.upd-state')).to_have_text('Update installed')
                        sheet=details(osp);expect(sheet).to_contain_text('running slot B');expect(sheet.locator('.upd-changes')).to_contain_text('What was updated');close(sheet)
                        fits('os-committed');page.screenshot(path=str(args.out/('updates-os-committed-%s-dpr%s.png'%(width,scale))))
                    else:
                        expect(osp.locator('.upd-banner[data-tone="error"]')).to_contain_text('trial of 1.1.0 failed its health check; still on 1.0.0',timeout=10000)
                        expect(osp.locator('.upd-state')).to_have_text('Update rolled back');expect(osp.locator('.upd-tile')).to_contain_text('1.1.0 (failed earlier; not offered)');expect(install(osp)).to_have_count(0)
                        fits('os-rolled-back');page.screenshot(path=str(args.out/('updates-os-rolled-back-%s-dpr%s.png'%(width,scale))))
                        home_says('Needs attention')
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
                    assert not js,js;page.close()
                browser.close()
        finally:stop.set();worker.join(10)
        assert not errors,errors
    print('Updates HTTPS walkthrough PASS (1440/1120/540/390px, DPR 1/2; one screen without scrolling; single-root, UI install, OS install committed and rolled back; automatic installs and advanced)')
if __name__=='__main__':main()
