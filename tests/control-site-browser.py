"""Local synthetic HTTPS owner-site walkthrough. Never calls PAM or a device.

Optional --out DIR also saves one-screen screenshots (1440x900, 1120x860, 390x844) there."""
import argparse
import asyncio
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
from owner_nav import SECTIONS,section,tab
from owner_fit import fits as one_screen,shoot
ROOT=Path(__file__).resolve().parents[1]
_parser=argparse.ArgumentParser();_parser.add_argument('--out',type=Path,default=None);SHOTS=_parser.parse_args().out
if SHOTS:SHOTS.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
import runtime as R
class FakeAuth:
    async def check(self,password=None):return 'synthetic' if password in (None,'synthetic-password') else None

class IdleBackend:
    def __init__(self):self.idle=60;self.token='a'*64
    def entries(self):return {}
    async def request(self,v):
        if v['op']=='set-idle':
            self.idle=v['seconds'];self.token='b'*64
        return {'idleSleepSec':self.idle,'token':self.token,'error':None,'service':{'id':'dim','active':'active','mode':'automatic','available':True}}

with tempfile.TemporaryDirectory()as folder:
    base=Path(folder);key=base/'key.pem';cert=base/'cert.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
    sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
    ready=threading.Event();stop=threading.Event();failures=[];shared={}
    async def serve():
        control=R.Control(base,auth=FakeAuth());control.certificate_sha256='synthetic-test-fingerprint';shared.update(core=control,loop=asyncio.get_running_loop())
        runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8'],service_client=IdleBackend()),access_log=None)
        await runner.setup();await web.SockSite(runner,sock,ssl_context=ctx).start();ready.set()
        try:
            while not stop.is_set():await asyncio.sleep(.05)
        finally:await runner.cleanup();control.close()
    def thread():
        try:asyncio.run(serve())
        except BaseException as error:failures.append(error);ready.set()
    worker=threading.Thread(target=thread);worker.start();ready.wait(5)
    def on_server(fn):
        done=threading.Event();box=[]
        def run():
            try:box.append(fn(shared['core']))
            finally:done.set()
        shared['loop'].call_soon_threadsafe(run);assert done.wait(5);return box[0] if box else None
    def face_live(core,title):
        core.face_seen=core.clock();core.face_layout='regions-v2'
        core.messages[('synthetic','new')]={'publisher':'synthetic','revision':1,'expires':core.clock()+120,'message':{'schema':1,'id':'new','type':'text','title':title,'placement':'card','content':{'body':'synthetic private body'}}}
    def face_gone(core):core.face_seen=None;core.messages.clear()
    def sign_out(page):
        # Laptops: the rail's Sign out. Phones: it is in the bottom bar's More sheet.
        if not page.get_by_role('button',name='Sign out',exact=True).count():page.get_by_role('button',name='More',exact=True).click()
        page.get_by_role('button',name='Sign out',exact=True).click()
    def session_lost(page,forbidden):
        """With a modal open, the next owner request answers 401: the sign-in form must be usable (no open or modal
        dialog left over it) and `forbidden` must be gone from the page. Then sign in by typing and clicking only."""
        page.route('**/owner/privacy',lambda r:r.fulfill(status=401,json={'error':'owner_login_required'}))
        page.evaluate("location.hash='#privacy'");expect(page.locator('#login')).to_be_visible();expect(page.locator('#owner')).to_be_hidden()
        page.unroute('**/owner/privacy')
        open_dialogs="()=>[...document.querySelectorAll('dialog')].filter(d=>d.open||d.matches(':modal')).length"
        assert page.evaluate(open_dialogs)==0,'a dialog survived the session'
        assert page.evaluate("()=>[...document.querySelectorAll('dialog input[type=password]')].every(i=>i.value==='')"),'typed password kept'
        if forbidden:assert forbidden not in page.content() and forbidden not in page.evaluate("document.documentElement.innerText+document.documentElement.textContent")
        expect(page.locator('#login input[type=password]')).to_be_focused()
        page.locator('#login input[type=password]').press_sequentially('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click(timeout=3000)
        expect(page.locator('#owner')).to_be_visible();expect(page.locator('#login')).to_be_hidden();expect(page.locator('#view-privacy')).to_be_visible()
        expect(page.locator('#view-privacy')).to_contain_text('Camera');assert page.evaluate(open_dialogs)==0,'a stale dialog reopened'
        if forbidden:assert forbidden not in page.content()
    def choose(page,group,name):
        # A segmented control: a labelled group of aria-pressed buttons (Text size, Temperature units, Preview a situation).
        page.get_by_role('group',name=group,exact=True).get_by_role('button',name=name,exact=True).click()
    def chosen(page,group,name):
        expect(page.get_by_role('group',name=group,exact=True).get_by_role('button',name=name,exact=True)).to_have_attribute('aria-pressed','true')
    def more_settings(page):
        more=page.locator('#view-mirror details.mirror-more')
        if more.get_attribute('open') is None:more.locator('summary').click()
        expect(more).to_have_attribute('open','')
    def fits(page,label):
        # Laptops: the Mirror page fits the window; nothing in the content column or the settings column scrolls or is clipped.
        m=page.evaluate("()=>{const c=document.querySelector('.content'),s=document.querySelector('#view-mirror .mirror-side');return {doc:document.documentElement.scrollHeight,ih:innerHeight,csh:c.scrollHeight,cch:c.clientHeight,ssh:s.scrollHeight,sch:s.clientHeight,sw:document.documentElement.scrollWidth,iw:innerWidth}}")
        assert m['doc']<=m['ih'] and m['csh']<=m['cch'] and m['ssh']<=m['sch'] and m['sw']<=m['iw'],(label,m)
    def mirror_live(page,wide):
        # The live status line in plain words, the read-only live view and the preview switch (which never writes).
        section(page,'Mirror');now=page.locator('#mirror-now');glass=page.locator('#view-mirror .mirror-glass')
        on_server(face_gone);expect(now).to_have_text('Mirror display not reporting',timeout=7000);expect(now).to_have_attribute('data-live','false')
        expect(page.locator('#view-mirror .mirror-tag')).to_have_text('Not live')
        # The renderer heartbeat counts as reporting for 5 s, so each live check refreshes it first.
        live=lambda:on_server(lambda c:face_live(c,'Shown live'))
        live();expect(now).to_have_attribute('data-live','true',timeout=7000)
        expect(now).to_have_text(re.compile(r'^(Awake\s*·\s*Showing Home|Asleep)\s*·\s*(Someone in front|Nobody there|Presence not reporting)$'))
        expect(page.locator('#mirror-cam')).to_contain_text('Camera');expect(page.locator('#mirror-cam')).to_have_attribute('href','#privacy')
        expect(page.locator('#view-mirror .mirror-tag')).to_have_text('Live')
        board=glass.locator('.fe-board');expect(board).to_have_count(1);expect(board).to_have_attribute('role','img')
        expect(board).to_have_attribute('aria-label',re.compile('^What the Mirror shows now: '))
        assert glass.locator('.fe-box[tabindex], .fe-h, .fe-tag, .fe-cols:visible').count()==0,'the live view is read-only'
        expect(board).to_have_attribute('data-overlay','main') # the live agent card is drawn over the face
        expect(glass.locator('.fe-card')).to_contain_text('Shown live');assert 'synthetic private body' not in page.content()
        chosen(page,'Preview a situation','Live')
        writes=[];page.on('request',lambda r:writes.append(r.method+' '+r.url) if '/owner/' in r.url and r.method!='GET' else None)
        live();expect(now).to_have_attribute('data-live','true',timeout=7000);before=now.text_content()
        choose(page,'Preview a situation','Asleep');chosen(page,'Preview a situation','Asleep')
        expect(now).to_have_text(before) # a preview never changes what the status line reports
        expect(page.locator('#view-mirror .mirror-tag')).to_have_text('Preview');expect(board).to_have_class(re.compile(r'\basleep\b'))
        expect(board).to_have_attribute('aria-label','Preview, Asleep: asleep');expect(board).to_have_attribute('data-overlay','none')
        choose(page,'Preview a situation','Someone in front');expect(board).not_to_have_class(re.compile(r'\basleep\b'))
        expect(board).to_have_attribute('aria-label','Preview, Someone in front: Home page, Someone in front')
        choose(page,'Preview a situation','Nobody there');expect(board).to_have_attribute('aria-label','Preview, Nobody there: Home page, Nobody there')
        page.wait_for_timeout(5500) # a full poll cycle while previewing
        choose(page,'Preview a situation','Live');expect(page.locator('#view-mirror .mirror-tag')).to_have_text('Live')
        expect(board).to_have_attribute('aria-label',re.compile('^What the Mirror shows now: '))
        assert writes==[],writes
        if wide:
            fits(page,'1120x860');page.set_viewport_size({'width':1440,'height':900});page.wait_for_timeout(300)
            fits(page,'1440x900');expect(page.locator('.mirror-body')).to_have_css('grid-template-columns',re.compile(r'^\S+px 190px \S+px$'))
            page.set_viewport_size({'width':1120,'height':860});page.wait_for_timeout(300)
        on_server(face_gone)
    def new_ia(page,phone):
        # Eight sections in rail order; old one-view hashes are aliases that land on their new home.
        links=page.locator('.phonebar a, .rail nav a') if phone else page.locator('.rail nav a')
        if phone:
            expect(page.locator('.rail')).to_be_hidden();expect(page.locator('.phonebar a')).to_have_text(['Home','Mirror','Schedule','Updates'])
            page.get_by_role('button',name='More',exact=True).click();sheet=page.get_by_role('dialog',name='More',exact=True)
            expect(sheet).to_be_visible();expect(sheet.locator('nav a')).to_have_text(['Privacy','Agents','Apps','System']);expect(sheet.get_by_role('button',name='Sign out',exact=True)).to_be_visible()
            page.keyboard.press('Escape');expect(sheet).to_be_hidden();expect(page.get_by_role('button',name='More',exact=True)).to_be_focused()
        else:
            expect(links).to_have_text(SECTIONS);expect(page.locator('.phonebar')).to_be_hidden()
            assert [links.nth(i).get_attribute('href') for i in range(8)]==['#'+name.lower() for name in SECTIONS]
        for old,new,view in [('display','#mirror','mirror'),('face','#mirror','mirror'),('motion','#schedule/motion','motion'),('schedules','#schedule','schedules'),
                             ('services','#system/services','services'),('ssh','#system/ssh','ssh'),('voice','#system/voice','voice'),('connect','#system/connect','connect')]:
            page.evaluate(f"location.hash='#{old}'");expect(page.locator('#view-'+view)).to_be_visible();assert page.evaluate('location.hash')==new,(old,new)
        page.evaluate("location.hash='#mirror/edit'");expect(page.locator('#view-face')).to_be_visible();expect(page.locator('[data-view=mirror]').first).to_have_attribute('aria-current','page')
        page.evaluate("location.hash='#schedule/motion'");expect(page.locator('#view-motion')).to_be_visible()
        expect(page.get_by_role('navigation',name='Schedule sections').get_by_role('link',name='Motion',exact=True)).to_have_attribute('aria-current','page')
        page.evaluate("location.hash='#system/nope'");expect(page.locator('#view-home')).to_be_visible()
        section(page,'Mirror');expect(page.get_by_role('link',name='edit layout Opens the layout editor')).to_have_attribute('href','#mirror/edit')
        page.get_by_role('link',name='edit layout Opens the layout editor').click();expect(page.locator('#view-face')).to_be_visible()
        page.get_by_role('link',name='Back to mirror settings',exact=True).click();expect(page.locator('#view-mirror')).to_be_visible()
        section(page,'Home')
    def home_and_logout(page,first):
        # Home auto-refreshes its partial summary without overwriting Display drafts.
        section(page,'Mirror')
        choose(page,'Text size','Default');on_server(lambda c:face_live(c,'Shown on show'))
        section(page,'Home')
        expect(page.locator('#showing li')).to_have_count(1);expect(page.locator('#showing')).to_contain_text('Shown on show')
        expect(page.locator('#face-state')).to_have_text('Mirror display connected');expect(page.locator('#home-checked')).to_contain_text('Checked ')
        assert 'synthetic private body' not in page.content()
        # Home is status only: four live tiles, each a link to its view, and no settings.
        home=page.locator('#view-home');tiles=home.locator('a.home-tile')
        expect(tiles).to_have_count(4);assert [tiles.nth(i).get_attribute('href') for i in range(4)]==['#mirror','#updates','#privacy','#agents']
        expect(home.locator('select, input, textarea')).to_have_count(0);expect(home).not_to_contain_text('Text size');expect(home).not_to_contain_text('Temperature')
        expect(tiles.nth(3)).to_contain_text('Shown on show');expect(tiles.nth(3)).to_contain_text('0 agent keys')
        # No update or privacy service here: those tiles say so instead of guessing.
        expect(tiles.nth(1)).to_contain_text('Status not available');expect(tiles.nth(2)).to_contain_text('Status not available')
        tiles.nth(1).click();expect(page.locator('#view-updates')).to_be_visible();assert page.evaluate('location.hash')=='#updates'
        section(page,'Home')
        section(page,'Mirror');chosen(page,'Text size','Default') # unsaved edit kept
        expect(page.locator('.mirror-save-state')).to_have_text('Unsaved changes')
        choose(page,'Text size','Extra large');section(page,'Home')
        on_server(face_gone);page.get_by_role('button',name='Refresh',exact=True).click()
        expect(page.locator('#showing li')).to_have_count(0);expect(page.locator('#face-state')).to_have_text('Mirror display not reporting')
        expect(page.locator('#showing-empty')).to_have_text('No active agent messages.')
        on_server(lambda c:face_live(c,'Shown on return'));page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(page.locator('#showing')).to_contain_text('Shown on return')
        reads=[];page.on('request',lambda r:reads.append(r.url) if r.url.endswith('/owner/state') else None)
        on_server(face_gone);expect(page.locator('#face-state')).to_have_text('Mirror display not reporting',timeout=7000)
        assert reads, 'visible Home did not refresh automatically'
        # The Mirror page reads /owner/state itself, so hidden Home is checked from Agents; the hidden Mirror page stops too.
        privacy=[];page.on('request',lambda r:privacy.append(r.url) if r.url.endswith('/owner/privacy') else None)
        section(page,'Agents');page.wait_for_timeout(150);n=len(reads);p0=len(privacy);page.wait_for_timeout(5500);assert len(reads)==n,'hidden Home kept polling'
        assert len(privacy)==p0,'hidden Mirror page kept polling';section(page,'Home')
        page.route('**/owner/state',lambda r:r.fulfill(status=503,json={'error':'authentication_unavailable'}))
        page.get_by_role('button',name='Refresh',exact=True).click()
        expect(page.locator('#home-checked')).to_contain_text('Could not check the Mirror. Last checked ');expect(page.locator('#home-checked')).to_have_attribute('data-stale','true')
        page.reload();page.wait_for_selector('#login:not([hidden])')
        expect(page.locator('#status')).to_have_attribute('data-tone','error');expect(page.locator('#status')).to_contain_text('Sign-in service is busy')
        page.unroute('**/owner/state');page.reload();page.wait_for_selector('#owner:not([hidden])')
        # Failed sign-out: secrets scrubbed, sticky error with Retry, and the honest reload still finds the live session.
        page.route('**/owner/logout',lambda r:r.fulfill(status=503,json={'error':'authentication_unavailable'}))
        sign_out(page);expect(page.locator('#owner')).to_be_hidden()
        expect(page.locator('#status')).to_contain_text('Sign-out not confirmed.');expect(page.locator('#status')).to_have_attribute('data-tone','error')
        assert page.locator('#key').inner_text()=='' and page.locator('#agent-setup').input_value()==''
        if first:page.wait_for_timeout(5000);expect(page.locator('#status')).to_contain_text('Sign-out not confirmed.')
        assert 'Signed out' not in page.locator('#status').inner_text()
        page.reload();page.wait_for_selector('#owner:not([hidden])')
        sign_out(page);expect(page.locator('#status')).to_contain_text('Sign-out not confirmed.')
        page.unroute('**/owner/logout');page.locator('#status').get_by_role('button',name='Retry').click()
        expect(page.locator('#status')).to_have_text('Signed out.')
        page.reload();page.wait_for_selector('#login:not([hidden])');expect(page.locator('#owner')).to_be_hidden()
    try:
        assert not failures,failures
        out=ROOT/'services/lumenos-control/evidence';out.mkdir(exist_ok=True)
        with sync_playwright()as p:
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            # A sign-in error (here the Mirror clock is not set yet) belongs to the form: directly
            # below it, on the form's own column, not at the far bottom-right of the window.
            # The web icon loads before sign-in, with no cookie asked for or set.
            page=browser.new_page(ignore_https_errors=True);page.goto(origin);page.wait_for_selector('#login:not([hidden])')
            assert page.locator('link[rel=icon]').get_attribute('href')=='/icon.svg'
            assert page.locator('link[rel=apple-touch-icon]').get_attribute('href')=='/icon-180.png'
            for path,kind,start in [('/icon.svg','image/svg+xml',b'<svg'),('/icon-180.png','image/png',b'\x89PNG'),('/favicon.ico','image/png',b'\x89PNG')]:
                icon=page.request.get(origin+path);assert icon.status==200 and icon.headers['content-type']==kind and icon.body().startswith(start),(path,icon.status,icon.headers)
                assert 'set-cookie' not in icon.headers,path
            assert not page.context.cookies(),'no session before sign-in';page.close()
            for width,height,scale in [(1440,900,1),(1120,860,1),(390,844,2)]:
                on_server(lambda c:(c.peer_buckets.clear(),c.buckets.clear()))
                page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=scale,ignore_https_errors=True)
                page.route('**/owner/login',lambda r:r.fulfill(status=503,json={'error':'clock_not_synchronized'}))
                page.goto(origin);page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                note=page.locator('#status');expect(note).to_have_text('Waiting for the Mirror clock to synchronize. Try again when it is online.')
                expect(note).to_have_attribute('data-tone','error');assert page.locator('[role=status]:visible').count()==1,'one live region'
                box=lambda sel:page.locator(sel).evaluate('e=>{const r=e.getBoundingClientRect();return [r.left,r.top,r.right,r.bottom]}')
                form=box('#login');button=box('#login button.primary');field=box('#login input');toast=box('#status')
                assert toast[1]>=button[3] and toast[1]-button[3]<=40,('directly below the sign-in button',width,button,toast)
                assert form[0]<=toast[0] and toast[2]<=form[2],('inside the form edges',width,form,toast)
                assert abs(toast[0]-field[0])<=1 and abs(toast[2]-field[2])<=1,('same column as the field',width,field,toast)
                assert toast[3]<=height and page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(width,toast)
                assert note.evaluate("e=>getComputedStyle(e).boxShadow")!='none','error tone kept'
                if SHOTS:SHOTS.mkdir(parents=True,exist_ok=True);page.screenshot(path=str(SHOTS/('signin-error-%s.png'%width)))
                page.close()
            for width,height,scale in [(1120,860,1),(540,960,2)]:
                # Test-only: refill the per-peer request budget for each viewport. Home also reads the
                # update, privacy and face status now, and both walkthroughs run inside one minute.
                on_server(lambda c:(c.peer_buckets.clear(),c.buckets.clear()))
                page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=scale,ignore_https_errors=True)
                errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(origin);page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
                page.wait_for_selector('#owner:not([hidden])')
                page.reload();page.wait_for_selector('#owner:not([hidden])')
                expect(page.locator('#login')).to_be_hidden()
                expect(page.locator('#view-home')).to_be_visible();expect(page.locator('#face-state')).to_be_visible()
                new_ia(page,width<760);expect(page.get_by_role('heading',level=1)).to_have_text('home')
                section(page,'Agents')
                page.get_by_label('Key name').fill('Sample agent');assert page.locator('#owner input[type=password]').count()==0
                dialog=page.locator('dialog.pw-confirm');page.get_by_role('button',name='Create key',exact=True).click();expect(dialog).to_contain_text('Sample agent');dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Create key',exact=True).click();expect(dialog).to_be_hidden();page.wait_for_selector('#secret:not([hidden])')
                assert page.locator('#qr svg').count()==1
                if width==1120:shoot(page,SHOTS,'agents-new-key')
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
                if width==1120:one_screen(page,'agents');shoot(page,SHOTS,'agents')
                page.reload();page.wait_for_selector('#owner:not([hidden])')
                expect(page.locator('#login')).to_be_hidden()
                assert page.locator('#key').inner_text()==''
                # Session lost while the one-time key sheet is open: the sheet closes, the key is scrubbed, sign-in works.
                on_server(lambda c:(c.peer_buckets.clear(),c.buckets.clear()))
                page.get_by_label('Key name').fill('Session probe');page.get_by_role('button',name='Create key',exact=True).click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Create key',exact=True).click()
                sheet=page.locator('dialog.agents-secret-sheet');expect(sheet).to_be_visible();assert sheet.evaluate("d=>d.matches(':modal')")
                lost=page.locator('#key').inner_text();assert len(lost)==43 and lost!=secret
                session_lost(page,lost)
                section(page,'Agents');expect(page.locator('#view-agents')).to_be_visible();expect(sheet).to_be_hidden()
                assert page.locator('#key').inner_text()=='' and page.locator('#qr svg').count()==0 and lost not in page.content()
                expect(page.locator('#keys li')).to_have_count(2)
                # Session lost while the password sheet is open with a half-typed password: closed as a cancel, nothing sent.
                page.locator('#keys li').last.get_by_role('button',name='Revoke').click();expect(dialog).to_be_visible();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-pass')
                assert dialog.evaluate("d=>d.matches(':modal')")
                session_lost(page,None)
                section(page,'Agents');expect(dialog).to_be_hidden();expect(page.locator('#keys li')).to_have_count(2)
                page.locator('#keys li').last.get_by_role('button',name='Revoke').click();expect(dialog).to_be_visible()
                assert dialog.get_by_label('Mirror password',exact=True).input_value()==''
                dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Revoke key',exact=True).click();expect(page.locator('#keys li')).to_have_count(1)
                on_server(lambda c:(c.peer_buckets.clear(),c.buckets.clear()))
                mirror_live(page,width>=1120)
                section(page,'Mirror');more_settings(page)
                expect(page.locator('.display-power')).to_contain_text('Backlight control is running.');expect(page.locator('#view-mirror')).not_to_contain_text('Saved now')
                expect(page.locator('.mirror-save-state')).to_have_text('Saved')
                page.get_by_label('Screen off after no motion').select_option('120')
                # Setup preference has its own CAS and does not overwrite an unsaved Display edit.
                choose(page,'Text size','Extra large')
                setting=page.get_by_role('checkbox',name='Show setup card on the mirror',exact=True)
                expect(setting).to_be_enabled();expect(setting).not_to_be_checked()
                setting.click();expect(setting).to_be_checked();expect(page.locator('.setup-setting-result')).to_contain_text('preference saved')
                chosen(page,'Text size','Extra large');expect(page.get_by_label('Screen off after no motion')).to_have_value('120')
                page.reload();expect(page.locator('#owner')).to_be_visible();more_settings(page);expect(setting).to_be_checked()
                # Another owner changes this same preference: CAS refuses, refresh reveals the actual value.
                cached=on_server(lambda c:c.setup_card.snapshot(owner=True))
                # Passive reads keep showing the old value until the stale change is sent; the refusal must then re-read the
                # setting explicitly (non-passive), not wait for a later passive poll.
                stale=[True];reveals=[]
                def setup_route(r):
                    passive=r.request.headers.get('x-lumenos-passive')=='1'
                    if r.request.method=='PUT':stale[0]=False
                    if r.request.method=='GET' and not passive and not stale[0]:reveals.append(r.request.url)
                    if r.request.method=='GET' and passive and stale[0]:r.fulfill(json=cached)
                    else:r.continue_()
                page.route('**/owner/setup',setup_route)
                on_server(lambda c:c.setup_card.save({'revision':c.setup_card.snapshot(owner=True)['revision'],'show_setup':False}))
                setting.click();expect(page.locator('.setup-setting-result')).to_contain_text('changed in another window');expect(setting).not_to_be_checked()
                assert reveals,'the refused change did not re-read the setting';page.unroute('**/owner/setup')
                setting.click();expect(setting).to_be_checked()
                page.route('**/owner/setup',lambda r:r.fulfill(status=503,json={'error':'opaque_internal_failure'}))
                setting.click();expect(page.locator('.setup-setting-state')).to_contain_text('not confirmed');expect(setting).to_be_disabled()
                expect(page.locator('.setup-setting-result')).not_to_contain_text('opaque_internal_failure')
                page.unroute('**/owner/setup');expect(setting).to_be_enabled(timeout=7000);expect(setting).to_be_checked()
                setting.click();expect(setting).not_to_be_checked()
                # A passive failure is a status error, not a claimed last mutation.
                page.route('**/owner/setup',lambda r:r.fulfill(status=503,json={'error':'service_unavailable'}) if r.request.method=='GET' and r.request.headers.get('x-lumenos-passive')=='1' else r.continue_())
                expect(setting).to_be_disabled(timeout=7000)
                expect(page.locator('.setup-setting-result')).not_to_contain_text('Last request:')
                page.unroute('**/owner/setup');expect(setting).to_be_enabled(timeout=7000)
                expect(page.locator('.setup-setting-result')).to_have_count(0)
                page.get_by_label('Screen off after no motion').select_option('120');choose(page,'Text size','Extra large');choose(page,'Temperature units','Celsius');page.get_by_role('button',name='Save settings').click();expect(page.get_by_role('button',name='Save settings')).to_be_enabled()
                chosen(page,'Text size','Extra large');chosen(page,'Temperature units','Celsius');expect(page.locator('.display-power')).to_contain_text('Idle timer saved for backlight control: 120 seconds.',timeout=7000)
                expect(page.locator('.mirror-save-state')).to_have_text('Saved');page.locator('#view-mirror details.mirror-more summary').click()
                assert page.locator('html').evaluate('(el)=>el.scrollWidth<=innerWidth')
                page.evaluate('document.fonts.ready.then(()=>true)');assert page.evaluate("document.fonts.check('16px Outfit')")
                for view,go in [('home',lambda:section(page,'Home')),('mirror',lambda:section(page,'Mirror')),('agents',lambda:section(page,'Agents')),('connect',lambda:tab(page,'System','Connect'))]:
                    go();page.wait_for_timeout(450)
                    assert page.locator('html').evaluate('(el)=>el.scrollWidth<=innerWidth'),view
                    page.screenshot(path=str(out/f'owner-{view}-{width}x{height}-dpr{scale}.png'),full_page=True)
                if width==1120:tab(page,'System','Connect');one_screen(page,'connect');expect(page.locator('#status')).to_have_text('',timeout=9000);shoot(page,SHOTS,'connect')  # one screen on laptops
                section(page,'Agents')
                page.locator('#keys li').last.get_by_role('button',name='Revoke').click();expect(dialog).to_be_visible();dialog.get_by_role('button',name='Cancel',exact=True).click();expect(page.locator('#keys li')).to_have_count(1)
                page.locator('#keys li').last.get_by_role('button',name='Revoke').click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Revoke key',exact=True).click();expect(page.locator('#keys li')).to_have_count(0)
                home_and_logout(page,width==1120)
                assert not errors,errors
                page.close()
            browser.close()
        print('Owner browser walkthrough PASS: login, create/QR/hide, session loss under the key sheet and the password sheet, settings, revoke, Home visible polling/hidden cancellation and manual refresh, failed+retried logout with reload, public skill, secret-free setup copy and reload/resume at 2 viewports')
    finally:stop.set();worker.join(5)
    assert not failures,failures
