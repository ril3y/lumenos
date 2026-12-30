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
from owner_nav import SECTIONS,section,tab
ROOT=Path(__file__).resolve().parents[1]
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
        for old,new,view in [('display','#mirror','display'),('face','#mirror','display'),('motion','#schedule','schedules'),('schedules','#schedule','schedules'),
                             ('services','#system/services','services'),('ssh','#system/ssh','ssh'),('voice','#system/voice','voice'),('connect','#system/connect','connect')]:
            page.evaluate(f"location.hash='#{old}'");expect(page.locator('#view-'+view)).to_be_visible();assert page.evaluate('location.hash')==new,(old,new)
        page.evaluate("location.hash='#mirror/edit'");expect(page.locator('#view-face')).to_be_visible();expect(page.locator('[data-view=mirror]').first).to_have_attribute('aria-current','page')
        page.evaluate("location.hash='#schedule/motion'");expect(page.locator('#view-motion')).to_be_visible()
        expect(page.get_by_role('navigation',name='Schedule sections').get_by_role('link',name='Motion',exact=True)).to_have_attribute('aria-current','page')
        page.evaluate("location.hash='#system/nope'");expect(page.locator('#view-home')).to_be_visible()
        section(page,'Mirror');expect(page.get_by_role('link',name='edit layout Opens the layout editor')).to_have_attribute('href','#mirror/edit')
        page.get_by_role('link',name='edit layout Opens the layout editor').click();expect(page.locator('#view-face')).to_be_visible()
        page.get_by_role('link',name='Back to mirror settings',exact=True).click();expect(page.locator('#view-display')).to_be_visible()
        section(page,'Home')
    def home_and_logout(page,first):
        # Home auto-refreshes its partial summary without overwriting Display drafts.
        section(page,'Mirror')
        page.get_by_label('Text size',exact=True).select_option('1');on_server(lambda c:face_live(c,'Shown on show'))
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
        section(page,'Mirror');expect(page.get_by_label('Text size',exact=True)).to_have_value('1') # unsaved edit kept
        page.get_by_label('Text size',exact=True).select_option('1.5');section(page,'Home')
        on_server(face_gone);page.get_by_role('button',name='Refresh',exact=True).click()
        expect(page.locator('#showing li')).to_have_count(0);expect(page.locator('#face-state')).to_have_text('Mirror display not reporting')
        expect(page.locator('#showing-empty')).to_have_text('No active agent messages.')
        on_server(lambda c:face_live(c,'Shown on return'));page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(page.locator('#showing')).to_contain_text('Shown on return')
        reads=[];page.on('request',lambda r:reads.append(r.url) if r.url.endswith('/owner/state') else None)
        on_server(face_gone);expect(page.locator('#face-state')).to_have_text('Mirror display not reporting',timeout=7000)
        assert reads, 'visible Home did not refresh automatically'
        section(page,'Mirror');page.wait_for_timeout(150);n=len(reads);page.wait_for_timeout(5500);assert len(reads)==n,'hidden Home kept polling';section(page,'Home')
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
                section(page,'Mirror')
                expect(page.locator('.display-power')).to_contain_text('Backlight control is running.');expect(page.locator('#view-display')).not_to_contain_text('Saved now')
                page.get_by_label('Screen off after no motion').fill('120')
                # Setup preference has its own CAS and does not overwrite an unsaved Display edit.
                page.get_by_label('Text size',exact=True).select_option('1.5')
                setting=page.get_by_role('checkbox',name='Show setup card on the mirror',exact=True)
                expect(setting).to_be_enabled();expect(setting).not_to_be_checked()
                setting.click();expect(setting).to_be_checked();expect(page.locator('.setup-setting-result')).to_contain_text('preference saved')
                expect(page.get_by_label('Text size',exact=True)).to_have_value('1.5');expect(page.get_by_label('Screen off after no motion')).to_have_value('120')
                page.reload();expect(page.locator('#owner')).to_be_visible();expect(setting).to_be_checked()
                # Another owner changes this same preference: CAS refuses, refresh reveals the actual value.
                cached=on_server(lambda c:c.setup_card.snapshot(owner=True))
                page.route('**/owner/setup',lambda r:r.fulfill(json=cached)if r.request.method=='GET'and r.request.headers.get('x-lumenos-passive')=='1'else r.continue_())
                on_server(lambda c:c.setup_card.save({'revision':c.setup_card.snapshot(owner=True)['revision'],'show_setup':False}))
                setting.click();expect(page.locator('.setup-setting-result')).to_contain_text('changed in another window');expect(setting).not_to_be_checked();page.unroute('**/owner/setup')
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
                page.get_by_label('Screen off after no motion').fill('120');page.get_by_label('Text size',exact=True).select_option('1.5');page.get_by_label('Temperature units').select_option('C');page.get_by_role('button',name='Save settings').click();expect(page.get_by_role('button',name='Save settings')).to_be_enabled()
                expect(page.get_by_label('Text size',exact=True)).to_have_value('1.5');expect(page.locator('.display-power')).to_contain_text('Idle timer saved for backlight control: 120 seconds.',timeout=7000)
                assert page.locator('html').evaluate('(el)=>el.scrollWidth<=innerWidth')
                page.evaluate('document.fonts.ready.then(()=>true)');assert page.evaluate("document.fonts.check('16px Outfit')")
                for view,go in [('home',lambda:section(page,'Home')),('mirror',lambda:section(page,'Mirror')),('agents',lambda:section(page,'Agents')),('connect',lambda:tab(page,'System','Connect'))]:
                    go();page.wait_for_timeout(450)
                    assert page.locator('html').evaluate('(el)=>el.scrollWidth<=innerWidth'),view
                    page.screenshot(path=str(out/f'owner-{view}-{width}x{height}-dpr{scale}.png'),full_page=True)
                section(page,'Agents')
                page.locator('#keys li').last.get_by_role('button',name='Revoke').click();expect(dialog).to_be_visible();dialog.get_by_role('button',name='Cancel',exact=True).click();expect(page.locator('#keys li')).to_have_count(1)
                page.locator('#keys li').last.get_by_role('button',name='Revoke').click();dialog.get_by_label('Mirror password',exact=True).fill('synthetic-password');dialog.get_by_role('button',name='Revoke key',exact=True).click();expect(page.locator('#keys li')).to_have_count(0)
                home_and_logout(page,width==1120)
                assert not errors,errors
                page.close()
            browser.close()
        print('Owner browser walkthrough PASS: login, create/QR/hide, settings, revoke, Home visible polling/hidden cancellation and manual refresh, failed+retried logout with reload, public skill, secret-free setup copy and reload/resume at 2 viewports')
    finally:stop.set();worker.join(5)
    assert not failures,failures
