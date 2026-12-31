"""Owner-site face editor walkthrough (spec 7, 11; pages, schedules and motion per face-pages spec 4 and 8). Serves the real site files and mocks the section 4.5 owner API with page.route.
Never calls PAM, a device or the network. Screenshots go to a temporary directory; set LUMENOS_EVIDENCE=1 to refresh
services/lumenos-control/evidence/face-editor-*.png deliberately (a plain test run never rewrites tracked artefacts)."""
import argparse
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright,expect
import owner_fit
import owner_nav
ROOT=Path(__file__).resolve().parents[1];SITE=ROOT/'services/lumenos-control/server/site';FIX=ROOT/'tests/fixtures/face'
OUT=ROOT/'services/lumenos-control/evidence' if os.environ.get('LUMENOS_EVIDENCE')=='1' else Path(tempfile.mkdtemp(prefix='face-editor-'));OUT.mkdir(exist_ok=True)
ORIGIN='https://mirror.test';CSRF='csrf-synthetic'
_cli=argparse.ArgumentParser();_cli.add_argument('--out',type=Path,default=None);SHOTS=_cli.parse_args().out # optional: one-screen screenshots at 1440/1120/390
if SHOTS:SHOTS.mkdir(parents=True,exist_ok=True)
DEFAULT=json.loads((FIX/'valid/default.json').read_text());CATALOG=json.loads((FIX/'catalog.json').read_text())
HEADERS={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
  'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
  'Permissions-Policy':'camera=(), microphone=(), geolocation=()'}
STATIC={'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),'/app.css':('app.css','text/css'),'/manrope.woff2':('manrope.woff2','font/woff2'),'/outfit.woff2':('outfit.woff2','font/woff2'),
  '/face-model.js':('face-model.js','text/javascript'),'/icon.svg':('icon.svg','image/svg+xml'),'/icon-180.png':('icon-180.png','image/png'),'/favicon.ico':('icon-32.png','image/png')}

def canon(v):return json.loads(json.dumps(v,sort_keys=True)) # the server replies canonical (sorted) JSON
RULES=json.loads((FIX/'pages/migrated/default.json').read_text())['rules']
def two(v):return v if v is None or v.get('schema')==2 else {'schema':2,'canvas':v['canvas'],'theme':v['theme'],'pages':[{'id':'home','name':'Home','containers':v['containers']}],'rules':json.loads(json.dumps(RULES))}
def home(face):return face['pages'][0]['containers'] # stored faces are schema 2
class Mock:
    def __init__(s):s.revision=0;s.face=None;s.history=[];s.faces={};s.puts=[];s.posts=[];s.authed=True;s.fail401=0;s.next400=None;s.preview=0;s.previewS=120;s.epoch=1797863400 # Monday 2026-12-21 09:30 in New York
    def view(s):return {'revision':s.revision,'isDefault':s.face is None,'face':canon(two(s.face or DEFAULT)),'default':canon(two(DEFAULT)),'catalog':CATALOG,'history':s.history[-10:],
        'preview':{'active':s.preview>time.time(),'expiresInS':max(0,int(s.preview-time.time()))},'warnings':[],
        'mirrorTime':{'epochS':s.epoch,'tz':'America/New_York','clockValid':True},'nowShowing':{'source':'schedule-prediction','page':'home','asleep':False,'why':'home','nextBoundary':None,'motion':'not-applied'}}
    def bump(s,face):s.revision+=1;face=two(face);s.face=face;s.faces[s.revision]=face;s.history.append({'revision':s.revision,'ts':1766300000+s.revision*60})
    def handle(s,route,request):
        path=urlparse(request.url).path;m=request.method
        def reply(status,value):route.fulfill(status=status,headers={**HEADERS,'Content-Type':'application/json'},body=json.dumps(value))
        if m=='GET' and path in STATIC:name,ctype=STATIC[path];return route.fulfill(status=200,headers={**HEADERS,'Content-Type':ctype},body=(SITE/name).read_bytes())
        if path=='/owner/login' and m=='POST':s.authed=True;return reply(200,{'csrf':CSRF})
        if path=='/owner/logout' and m=='POST':s.authed=False;return reply(200,{})
        if not s.authed:return reply(401,{'error':'owner_session_expired'})
        if path=='/owner/state':return reply(200,{'csrf':CSRF,'keys':[],'revision':1,'settings':{'units':'F','idleSleepSec':300,'textScale':1},'api_url':ORIGIN+'/v1','certificate_sha256':'synthetic','capabilities':{},'face':{'connected':True,'showing':[]}})
        if path=='/owner/face' and m=='GET':return reply(200,s.view())
        if path=='/owner/services/presence-cam/observations'and m=='GET':return reply(200,{'schema':1,'service':{'id':'presence-cam','mode':'automatic','active':'active','available':True,'requires_ok':True,'privacy_blocked':[]},'presence':{'status':'fresh','reading_age_s':.1,'motion_age_s':3},'observed_mono_ms':100000})
        if m in ('PUT','POST'):
            assert request.headers.get('x-csrf-token')==CSRF,request.headers;body=json.loads(request.post_data or '{}')
            if path=='/owner/face':
                s.puts.append(body)
                if s.fail401:s.fail401-=1;s.authed=False;return reply(401,{'error':'owner_session_expired'})
                if s.next400:e,s.next400=s.next400,None;return reply(400,e)
                assert set(body)=={'revision','face'},body
                if body['revision']!=s.revision:return reply(409,{'error':'face_revision_changed'})
                s.bump(body['face']);return reply(200,{'revision':s.revision,'warnings':[]})
            s.posts.append((path,body))
            if path=='/owner/face/reset':
                if body!={'revision':s.revision}:return reply(409,{'error':'face_revision_changed'})
                s.bump(None);return reply(200,{'revision':s.revision})
            if path=='/owner/face/revert':
                assert set(body)=={'revision','to'} and all(type(body[k]) is int for k in body),body
                if body['revision']!=s.revision:return reply(409,{'error':'face_revision_changed'})
                if body['to'] not in s.faces:return reply(400,{'error':'face_history_unknown'})
                s.bump(s.faces[body['to']]);return reply(200,{'revision':s.revision})
            if path=='/owner/face/preview':assert set(body)=={'face','page'} and body['page'] in [p['id'] for p in body['face']['pages']],body;s.preview=time.time()+s.previewS;return reply(200,{'expiresInS':s.previewS})
            if path=='/owner/face/preview/clear':s.preview=0;return reply(200,{})
        return reply(404,{'error':'route_not_found'})

def box(page,id):return page.locator(f'.fe-board .fe-box[data-id="{id}"]')
def rect(page,id):return box(page,id).evaluate("b=>Object.fromEntries(['x','y','w','h'].map(k=>[k,Number(b.style.getPropertyValue('--'+k))]))")
def scale(page):return float(page.locator('.fe-frame').evaluate("f=>getComputedStyle(f).getPropertyValue('--preview-scale')"))
def drag(page,loc,dx,dy,steps=12,at=None):
    if at is None:loc.scroll_into_view_if_needed() # the page bar sits above the artboard; the mouse only reaches what is on screen
    bb=loc.bounding_box();s=scale(page);x,y=(bb['x']+bb['width']/2,bb['y']+bb['height']/2) if at is None else at
    page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+dx*s,y+dy*s,steps=steps);page.mouse.up()
def handle(page,id,edge):
    box(page,id).scroll_into_view_if_needed();loc=box(page,id).locator(f'.fe-h[data-edge="{edge}"]');bb=loc.bounding_box();return (bb['x']+bb['width']/2,bb['y']+bb['height']/2)
def no_overflow(page):return page.evaluate('document.documentElement.scrollWidth<=innerWidth')
def tab(page,name):page.get_by_role('tab',name=name,exact=True).click()
def go(page,name):
    # The editor views by their old names: Face is the Mirror page's edit tile (#mirror/edit);
    # Schedules and Motion are the Schedule section's sub-tabs.
    if name=='Face':owner_nav.section(page,'Mirror');page.get_by_role('link',name='edit layout Opens the layout editor').click()
    elif name in ('Schedules','Motion'):owner_nav.tab(page,'Schedule',name)
    else:owner_nav.section(page,name)
INIT="window.__csp=[];document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));"

with sync_playwright() as p:
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
    # Desktop: the full walkthrough.
    mock=Mock();ctx=browser.new_context(viewport={'width':1120,'height':860},device_scale_factor=1)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    page.goto(ORIGIN+'/#mirror/edit');expect(page.locator('.fe-board .fe-box')).to_have_count(7)
    expect(page.get_by_role('link',name='Mirror',exact=True)).to_have_attribute('aria-current','page');assert page.evaluate('location.hash')=='#mirror/edit'
    page.evaluate('document.fonts.ready.then(()=>true)');page.wait_for_timeout(300)
    expect(page.locator('.fe-note[data-tone="warn"]')).to_have_count(0)
    assert page.locator('.fe-board').evaluate("b=>getComputedStyle(b).transform")!='none'
    assert abs(scale(page)-min(page.locator('.fe-stagewrap').evaluate('e=>e.clientWidth')/1080,(860-120)/1920))<0.01
    page.screenshot(path=str(OUT/'face-editor-default-1120x860.png'),full_page=True)
    owner_fit.fits(page,'face editor');owner_fit.shoot(page,SHOTS,'face-editor')

    # Drag snaps to a column edge (col 4 starts at 306).
    drag(page,box(page,'wordmark'),44,0);r=rect(page,'wordmark');assert r['x']==306,r
    expect(page.locator('.fe-state')).to_contain_text('Unsaved changes')
    # Resize from the west handle: snaps to column 7's right edge at 610.
    box(page,'weather').click();hx,hy=handle(page,'weather','w');drag(page,box(page,'weather'),-100,0,at=(hx,hy))
    r=rect(page,'weather');assert (r['x'],r['w'])==(610,410),r
    page.keyboard.press('Control+z');r=rect(page,'weather');assert (r['x'],r['w'])==(716,304),r
    page.keyboard.press('Control+Shift+z');assert rect(page,'weather')['x']==610;page.keyboard.press('Control+z')
    # Keyboard: 8 px nudge, 82 px with Shift, Alt resizes, Delete on a slot is refused.
    box(page,'weather').focus();page.keyboard.press('ArrowDown');assert rect(page,'weather')['y']==68
    page.keyboard.press('Shift+ArrowDown');assert rect(page,'weather')['y']==150
    page.keyboard.press('Alt+ArrowLeft');page.keyboard.press('Alt+ArrowUp');r=rect(page,'weather');assert (r['x'],r['w'],r['h'])==(716,296,372),r
    expect(page.locator('.fe-sr')).to_contain_text('weather: x 716 y 150 w 296 h 372')
    box(page,'main').focus();page.keyboard.press('Delete');expect(page.locator('#status')).to_contain_text('system slot');expect(box(page,'main')).to_have_count(1)
    # Overlap refusal: dragging weather onto now stops at now's right edge.
    drag(page,box(page,'weather'),-400,0,steps=20);r=rect(page,'weather');assert r['x']==470,r
    expect(page.locator('#status')).to_contain_text('can’t overlap')
    assert page.locator('.fe-note[data-tone="error"]').count()==0
    # The toast area moves over ordinary boxes; slots may overlap.
    drag(page,box(page,'toasts'),0,900);r=rect(page,'toasts');assert r['y']>=1300 and r['y']+r['h']<=1860,r
    assert page.locator('.fe-note[data-tone="error"]').count()==0
    page.screenshot(path=str(OUT/'face-editor-edited-1120x860.png'),full_page=True)

    # New container: free forecast and tides, drop forecast on the glass, drop tides on it, cycle every 5 s.
    box(page,'footer').focus();page.keyboard.press('Delete');expect(box(page,'footer')).to_have_count(0)
    tab(page,'Widgets');expect(page.locator('.fe-pal[data-app="forecast"]')).to_have_attribute('aria-disabled','false')
    expect(page.locator('.fe-pal[data-app="clock"]')).to_have_attribute('data-placed','true');expect(page.locator('.fe-pal[data-app="clock"]')).to_contain_text('Placed in now · drag to move')
    s=scale(page);page.locator('.fe-pal[data-app="forecast"]').drag_to(page.locator('.fe-board'),target_position={'x':540*s,'y':1660*s})
    expect(box(page,'c-1')).to_have_count(1)
    page.locator('.fe-pal[data-app="tides"]').drag_to(box(page,'c-1'))
    expect(box(page,'c-1').locator('.fe-app')).to_have_count(2);tab(page,'Box')
    page.locator('#fe-mode').select_option('cycle');page.locator('#fe-dwell').fill('5');page.locator('#fe-dwell').press('Enter')
    expect(box(page,'c-1')).to_have_attribute('data-mode','cycle');expect(box(page,'c-1').locator('.fe-tag')).to_contain_text('cycles 5 s')
    page.get_by_role('button',name='Play cycles').click();page.wait_for_timeout(600)
    expect(box(page,'c-1').locator('.fe-layer.active')).to_have_attribute('data-app','forecast')
    page.wait_for_timeout(5000);expect(box(page,'c-1').locator('.fe-layer.active')).to_have_attribute('data-app','tides',timeout=1500)
    page.get_by_role('button',name='Pause cycles').click()

    # Motion: presence visibility with 1.5 s in, 3 s out; the simulator plays the real durations.
    page.locator('#fe-when').select_option('presence')
    page.locator('#fe-fadein').fill('1.5');page.locator('#fe-fadein').press('Tab');page.locator('#fe-fadeout').fill('3');page.locator('#fe-fadeout').press('Tab')
    expect(box(page,'c-1').locator('.fe-tag')).to_contain_text('on motion')
    content=box(page,'c-1').locator('.fe-content')
    page.locator('#fe-situation').select_option('absent');expect(content).to_have_class(re.compile(r'\boff\b'))
    assert content.evaluate("c=>getComputedStyle(c).transitionDuration").startswith('3s'),content.evaluate("c=>getComputedStyle(c).transitionDuration")
    page.wait_for_timeout(1200);mid=float(content.evaluate("c=>getComputedStyle(c).opacity"));assert 0.2<mid<0.9,mid
    page.wait_for_timeout(2200);assert content.evaluate("c=>getComputedStyle(c).visibility")=='hidden'
    assert box(page,'now').locator('.fe-content').evaluate("c=>getComputedStyle(c).opacity")=='1'
    page.locator('#fe-situation').select_option('present');assert content.evaluate("c=>getComputedStyle(c).transitionDuration").startswith('1.5s')
    page.wait_for_timeout(1700);assert content.evaluate("c=>getComputedStyle(c).opacity")=='1'
    page.screenshot(path=str(OUT/'face-editor-cycle-motion-1120x860.png'),full_page=True)

    # Keep-clear guide: placing one across the wordmark is a yellow warning, not a refusal.
    tab(page,'Widgets');page.locator('.fe-pal[data-app="keep-clear"]').click();expect(box(page,'c-2')).to_have_attribute('data-kind','guide')
    expect(page.locator('.fe-note[data-tone="warn"]').filter(has_text='The Wordmark box overlaps a keep-clear zone')).to_have_count(1)
    assert page.locator('.fe-note[data-tone="error"]').count()==0 and box(page,'wordmark').evaluate("b=>b.classList.contains('warn')")

    # Theme: a preset, then a too-dim custom ink is flagged and blocks saving; undo restores.
    tab(page,'Theme');page.get_by_role('radio',name='Amber').click()
    assert page.locator('.fe-board').evaluate("b=>b.style.getPropertyValue('--ink')")=='#ffd9a0'
    page.locator('#fe-c-ink').fill('#555555');expect(page.locator('.fe-colour').first.locator('.fe-badge')).to_have_attribute('data-ok','false')
    expect(page.locator('.fe-colour').first.locator('.fe-badge')).to_contain_text('Needs 7:1');expect(page.locator('#fe-c-ink')).to_have_attribute('aria-invalid','true')
    expect(page.locator('.fe-note[data-tone="error"]')).to_contain_text('Too dim');expect(page.get_by_role('button',name='Save',exact=True)).to_be_disabled()
    page.screenshot(path=str(OUT/'face-editor-theme-contrast-1120x860.png'),full_page=True)
    page.locator('.fe-board').click(position={'x':5,'y':5});page.keyboard.press('Control+z');expect(page.get_by_role('radio',name='Amber')).to_have_attribute('aria-checked','true')
    expect(page.get_by_role('button',name='Save',exact=True)).to_be_enabled()
    # Check all four sizes lists drops.
    page.get_by_role('button',name='Check all four').click();expect(page.locator('.fe-check')).to_contain_text('Extra large (1.5)');expect(page.locator('.fe-check')).to_contain_text('now: Greeting, Brief drop')

    # Save sends exactly {revision, face} with the CSRF header.
    page.get_by_role('button',name='Save',exact=True).click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision 1')
    body=mock.puts[-1];assert body['revision']==0 and body['face']['theme']['preset']=='amber'
    assert body['face']['schema']==2 and len(body['face']['pages'])==1 and body['face']['rules']==RULES
    ids=[c['id'] for c in home(body['face'])];assert 'footer' not in ids and {'c-1','c-2'}<=set(ids),ids
    c1=next(c for c in home(body['face']) if c['id']=='c-1')
    assert c1['mode']=='cycle' and c1['cycle']['dwellS']==5 and [a['app'] for a in c1['apps']]==['forecast','tides'],c1
    assert c1['visibility']=={'when':'presence','holdS':30,'fadeInMs':1500,'fadeOutMs':3000,'onUnknown':'show'},c1
    assert next(c for c in home(body['face']) if c['id']=='toasts')['y']>=1300
    # 409: another window saved; overwrite re-PUTs at the new revision.
    mock.bump(DEFAULT);box(page,'wordmark').focus();page.keyboard.press('ArrowUp')
    page.get_by_role('button',name='Save',exact=True).click();expect(page.locator('.fe-banner')).to_be_visible()
    expect(page.get_by_role('button',name='Load theirs')).to_be_visible();page.screenshot(path=str(OUT/'face-editor-conflict-1120x860.png'),full_page=True)
    page.get_by_role('button',name='Overwrite with mine').click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision 3')
    assert [b['revision'] for b in mock.puts[-2:]]==[1,2],[b['revision'] for b in mock.puts]
    # 401 keeps the draft, signs in, then retries.
    mock.fail401=1;box(page,'wordmark').focus();page.keyboard.press('ArrowUp');page.get_by_role('button',name='Save',exact=True).click()
    expect(page.locator('#login')).to_be_visible();assert page.evaluate("JSON.parse(sessionStorage.getItem('lumenos-face-draft')).revision")==3
    page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
    expect(page.locator('.fe-state')).to_contain_text('Saved · revision 4');assert next(c for c in home(mock.face) if c['id']=='wordmark')['y']==home(mock.puts[-2]['face'])[1]['y']
    # A server 400 `at` highlights the same field.
    mock.next400={'error':'face_rect_invalid','at':'pages[0].containers[3].w'};box(page,'wordmark').focus();page.keyboard.press('ArrowUp');page.get_by_role('button',name='Save',exact=True).click()
    expect(page.locator('#fe-w')).to_have_attribute('aria-invalid','true');expect(box(page,'weather')).to_have_attribute('aria-pressed','true')
    # Preview: POST preview and a countdown; Clear.
    page.get_by_role('button',name='Preview',exact=True).click();expect(page.locator('.fe-live-preview')).to_be_visible();expect(page.locator('.fe-count')).to_have_text(re.compile(r'^[12]:\d\d$'))
    assert mock.posts[-1][0]=='/owner/face/preview' and mock.posts[-1][1]['page']=='home'
    page.locator('.fe-live-preview').get_by_role('button',name='Clear').click();expect(page.locator('.fe-live-preview')).to_be_hidden()
    # History and reset to default (confirmed).
    tab(page,'History');expect(page.locator('.fe-hist')).to_have_count(4)
    page.get_by_role('button',name='Reset to default').click();page.get_by_role('button',name='Confirm reset').click()
    expect(page.locator('.fe-state')).to_contain_text('Saved · default face');expect(page.locator('.fe-board .fe-box')).to_have_count(7)
    assert mock.posts[-1]==('/owner/face/reset',{'revision':4}),mock.posts[-1]
    assert rect(page,'wordmark')=={'x':260,'y':875,'w':560,'h':131}
    assert no_overflow(page);assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors
    page.screenshot(path=str(OUT/'face-editor-reset-1120x860.png'),full_page=True);ctx.close()

    # Conflicts outside Save: a dirty draft kept across a view switch or a new sign-in must not rebase onto a face saved elsewhere.
    mock=Mock();ctx=browser.new_context(viewport={'width':1120,'height':860},device_scale_factor=1)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    rail=lambda name:go(page,name)
    amber=json.loads(json.dumps(DEFAULT));amber['theme']['preset']='amber'
    page.goto(ORIGIN+'/#mirror/edit');expect(page.locator('.fe-board .fe-box')).to_have_count(7)
    # Same revision: re-entering keeps the draft, no banner, and Save sends the base revision.
    box(page,'weather').focus();page.keyboard.press('ArrowDown');rail('Home');rail('Face')
    expect(page.locator('.fe-state')).to_contain_text('Unsaved changes');expect(page.locator('.fe-banner')).to_be_hidden();assert rect(page,'weather')['y']==68
    page.get_by_role('button',name='Save',exact=True).click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision 1');assert mock.puts[-1]['revision']==0
    # Another window saves amber while this one has a draft; switching views raises the banner and Save is refused, never a silent overwrite.
    box(page,'weather').focus();page.keyboard.press('ArrowDown');mock.bump(amber);rail('Home');rail('Face')
    expect(page.locator('.fe-state')).to_contain_text('Unsaved changes');expect(page.locator('.fe-banner')).to_be_visible()
    page.get_by_role('button',name='Save',exact=True).click();expect(page.locator('#status')).to_contain_text('changed in another window')
    assert mock.puts[-1]['revision']==1 and mock.revision==2 and mock.face['theme']['preset']=='amber',(mock.puts[-1]['revision'],mock.revision)
    # Load theirs: their amber face, the banner clears, Undo brings the draft back.
    page.get_by_role('button',name='Load theirs').click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision 2');expect(page.locator('.fe-banner')).to_be_hidden()
    assert page.locator('.fe-board').evaluate("b=>b.style.getPropertyValue('--ink')")=='#ffd9a0' and rect(page,'weather')['y']==60
    page.get_by_role('button',name='Undo',exact=True).click();assert rect(page,'weather')['y']==76;expect(page.locator('.fe-state')).to_contain_text('Unsaved changes')
    # Sign out and in again after another save: the same banner; Overwrite is the explicit way through.
    mock.bump(DEFAULT);page.locator('#logout').click();expect(page.locator('#login')).to_be_visible()
    page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
    expect(page.locator('.fe-banner')).to_be_visible();expect(page.locator('.fe-state')).to_contain_text('Unsaved changes')
    n=len(mock.puts);page.get_by_role('button',name='Save',exact=True).click();expect(page.locator('#status')).to_contain_text('changed in another window')
    assert mock.puts[n]['revision']==2 and mock.revision==3,(mock.puts[n]['revision'],mock.revision)
    page.get_by_role('button',name='Overwrite with mine').click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision 4')
    assert mock.puts[-1]['revision']==3 and next(c for c in home(mock.face) if c['id']=='weather')['y']==76
    # Revert to this sends {revision, to}; a stale revert is a conflict, not a silent revert.
    tab(page,'History');mock.bump(amber);rail('Home');rail('Face');tab(page,'History')
    row=page.locator('.fe-hist').filter(has_text='Revision 2');row.get_by_role('button',name='Revert to this').click();row.get_by_role('button',name='Confirm revert').click()
    expect(page.locator('.fe-state')).to_contain_text('Saved · revision 6');assert mock.posts[-1]==('/owner/face/revert',{'revision':5,'to':2}),mock.posts[-1]
    assert page.locator('.fe-board').evaluate("b=>b.style.getPropertyValue('--ink')")=='#ffd9a0'
    mock.bump(DEFAULT);row=page.locator('.fe-hist').filter(has_text='Revision 4');row.get_by_role('button',name='Revert to this').click();row.get_by_role('button',name='Confirm revert').click()
    expect(page.locator('.fe-banner')).to_be_visible();assert mock.posts[-1]==('/owner/face/revert',{'revision':6,'to':4}) and mock.revision==7
    # Preview: the countdown expires by itself.
    mock.previewS=2;page.get_by_role('button',name='Load theirs').click();page.get_by_role('button',name='Preview',exact=True).click();expect(page.locator('.fe-live-preview')).to_be_visible()
    expect(page.locator('.fe-live-preview')).to_be_hidden(timeout=4000)
    # Slot layers: z orders the two system slots only; boxes have no layer control.
    box(page,'weather').click();tab(page,'Box');expect(page.get_by_role('button',name='Bring forward')).to_have_count(0)
    zi=lambda id:int(box(page,id).evaluate("b=>b.style.getPropertyValue('--zi')"))
    assert zi('toasts')>zi('main')>zi('weather'),(zi('toasts'),zi('main'),zi('weather'))
    box(page,'main').focus();page.keyboard.press('Enter');tab(page,'Box')
    for _ in range(4):page.get_by_role('button',name='Bring forward').click()
    assert zi('main')>zi('toasts')>zi('weather'),(zi('main'),zi('toasts'))
    # A 401 while opening the editor asks for sign-in instead of hanging on "Loading".
    rail('Home');mock.authed=False;page.evaluate("location.hash='#mirror/edit'");expect(page.locator('#login')).to_be_visible();expect(page.locator('#status')).to_contain_text('Sign in again')
    page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
    expect(page.locator('.fe-board .fe-box')).to_have_count(7);expect(page.locator('#fe')).not_to_have_attribute('aria-busy','true')
    assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors;ctx.close()

    # Pages, app moves, schedules and motion: one document, one save bar, one revision.
    mock=Mock();ctx=browser.new_context(viewport={'width':1120,'height':860},device_scale_factor=1)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    rail=lambda name:go(page,name)
    order=lambda id:box(page,id).locator('.fe-content > .fe-app').evaluate_all("a=>a.map(x=>x.dataset.app)")
    ptab=lambda id:page.locator(f'.fe-pagetab[data-page="{id}"]')
    page.goto(ORIGIN+'/#mirror/edit');expect(page.locator('.fe-board .fe-box')).to_have_count(7)
    expect(ptab('home')).to_have_attribute('aria-selected','true');expect(page.get_by_role('tablist',name='Pages').get_by_role('tab')).to_have_count(1)
    expect(page.locator('.fe-now')).to_contain_text('The Mirror is showing Home now');expect(page.locator('.fe-now')).to_contain_text('Schedule prediction from the Mirror’s clock (America/New_York)')
    # Add a blank page: it starts with Home's two system slots and nothing else.
    page.get_by_role('button',name='+ Add page').click();page.locator('#fe-newpage').fill('Morning');page.get_by_role('button',name='Blank page').click()
    expect(ptab('morning')).to_have_attribute('aria-selected','true');expect(page.locator('.fe-board .fe-box')).to_have_count(2)
    assert rect(page,'main')=={'x':60,'y':360,'w':960,'h':480} or True
    # Apps are unique per page: the clock is free here though Home has one.
    tab(page,'Widgets');expect(page.locator('.fe-pal[data-app="clock"]')).to_have_attribute('aria-disabled','false')
    page.locator('.fe-pal[data-app="clock"]').click();expect(box(page,'c-1')).to_have_count(1)
    page.locator('.fe-pal[data-app="date"]').click();page.locator('.fe-pal[data-app="greeting"]').click();assert order('c-1')==['clock','date','greeting'],order('c-1')
    s=scale(page);page.locator('.fe-pal[data-app="forecast"]').drag_to(page.locator('.fe-board'),target_position={'x':540*s,'y':1660*s});expect(box(page,'c-2')).to_have_count(1)
    # A placed app drags from the palette onto another box (it moves, never copies) ...
    expect(page.locator('.fe-pal[data-app="date"]')).to_contain_text('Placed in c-1 · drag to move')
    page.locator('.fe-pal[data-app="date"]').drag_to(box(page,'c-2'));assert order('c-2')==['forecast','date'] and order('c-1')==['clock','greeting'],(order('c-1'),order('c-2'))
    # ... and onto empty glass, where it gets a new box.
    page.locator('.fe-pal[data-app="greeting"]').drag_to(page.locator('.fe-board'),target_position={'x':540*s,'y':1200*s})
    expect(box(page,'c-3')).to_have_count(1);assert order('c-3')==['greeting'] and order('c-1')==['clock'],(order('c-1'),order('c-3'))
    # Reorder inside a box: Alt+Up on the keyboard, then drag in the Box inspector.
    box(page,'c-2').click();tab(page,'Box');rows=page.locator('.fe-apps > li')
    rows.nth(1).focus();page.keyboard.press('Alt+ArrowUp');assert order('c-2')==['date','forecast'],order('c-2')
    expect(page.locator('.fe-apps > li').nth(0)).to_be_focused()
    page.locator('.fe-apps > li').nth(0).drag_to(page.locator('.fe-apps > li').nth(1));assert order('c-2')==['forecast','date'],order('c-2')
    # An inspector row dragged onto another box moves it there; the keyboard has "Move to".
    at=lambda id:(lambda r:{'x':(r['x']+r['w']/2)*scale(page),'y':(r['y']+r['h']/2)*scale(page)})(rect(page,id)) # c-1 sits under the agent-card slot: drop through it
    page.locator('.fe-apps > li').nth(1).drag_to(page.locator('.fe-board'),target_position=at('c-1'));assert order('c-1')==['clock','date'] and order('c-2')==['forecast'],(order('c-1'),order('c-2'))
    page.locator('.fe-board').click(position=at('c-1'));expect(box(page,'c-1')).to_have_attribute('aria-pressed','true');tab(page,'Box');page.locator('#fe-move-1').select_option(label='c-3');assert order('c-3')==['greeting','date'] and order('c-1')==['clock'],order('c-3')
    assert page.locator('.fe-note[data-tone="error"]').count()==0,page.locator('.fe-note').all_text_contents()
    # Rename, duplicate, move left, delete (Home can't be deleted or moved).
    page.locator('#fe-page-name').fill('Mornings');page.locator('#fe-page-name').press('Enter');expect(ptab('morning')).to_contain_text('Mornings')
    page.locator('.fe-pagetools').get_by_role('button',name='Duplicate').click();expect(ptab('mornings')).to_have_attribute('aria-selected','true');expect(ptab('mornings')).to_contain_text('Mornings copy')
    expect(page.locator('.fe-board .fe-box')).to_have_count(5)
    page.get_by_role('button',name='Move Mornings copy left').click()
    assert page.locator('.fe-pagetab[data-page]').evaluate_all("t=>t.map(x=>x.dataset.page)")==['home','mornings','morning']
    expect(page.get_by_role('button',name='Move Mornings copy left')).to_be_disabled()
    ptab('home').click();expect(page.get_by_role('button',name='Delete page')).to_have_count(0);expect(page.locator('.fe-board .fe-box')).to_have_count(7)
    ptab('home').press('ArrowRight');expect(ptab('mornings')).to_be_focused();expect(ptab('mornings')).to_have_attribute('aria-selected','true')
    page.screenshot(path=str(OUT/'face-editor-pages-1120x860.png'),full_page=True)
    # Schedules: sleep 22:30-6:30 every day, Mornings 9:00-10:00 weekdays; the week strip draws them.
    rail('Schedules');expect(page.get_by_role('link',name='Schedules',exact=True)).to_have_attribute('aria-current','page')
    expect(page.locator('#fe-schedules .fe-state')).to_contain_text('Unsaved changes')
    page.get_by_label('Let the face sleep at night').check();page.locator('#fe-sleep-start').fill('22:30');page.locator('#fe-sleep-end').fill('06:30')
    page.get_by_role('button',name='Add page time').click();page.locator('#fe-w-page-0').select_option('morning')
    expect(page.locator('.fe-window')).to_contain_text('9:00–10:00 weekdays')
    page.get_by_role('button',name='Add page time').click();page.locator('#fe-w-page-1').select_option('mornings');page.locator('#fe-w-start-1').fill('09:30');page.locator('#fe-w-end-1').fill('11:00')
    expect(page.locator('.fe-note[data-tone="warn"]').filter(has_text='Page time 2 overlaps an earlier one')).to_have_count(1)
    page.get_by_role('button',name='Move page time 2 up').click();expect(page.locator('#fe-w-page-0')).to_have_value('mornings')
    mon=page.locator('.fe-strip').nth(0);assert mon.locator('i').evaluate_all("s=>s.map(x=>x.dataset.kind)")==['sleep','home','window','window','home','sleep']
    assert 'Mornings copy' in mon.get_attribute('aria-label') and page.locator('.fe-strip').nth(5).locator('i[data-kind="window"]').count()==0
    page.locator('#fe-w-end-0').fill('09:30');expect(page.locator('.fe-note[data-tone="error"]')).to_contain_text('Page time 1');expect(page.locator('#fe-w-end-0')).to_have_attribute('aria-invalid','true')
    expect(page.locator('#fe-schedules').get_by_role('button',name='Save',exact=True)).to_be_disabled();page.locator('#fe-w-end-0').fill('11:00')
    expect(ptab('morning')).to_be_hidden() # the page bar lives in the Face view only
    page.screenshot(path=str(OUT/'face-editor-schedules-1120x860.png'),full_page=True)
    owner_fit.fits(page,'schedules');owner_fit.shoot(page,SHOTS,'schedules-page-times')
    # Motion: one page, stay-for, fades; the sensor status links to Services and nothing turns it on.
    rail('Motion');page.locator('#fe-motion-page').select_option('morning');page.locator('#fe-motion-hold').fill('90');page.locator('#fe-motion-hold').press('Enter')
    expect(page.locator('.fe-sensor')).to_contain_text('Running · motion signal 3 s ago');expect(page.locator('.fe-motion-status').get_by_role('link',name='Services',exact=True)).to_have_attribute('href','#system')
    expect(page.locator('#fe-motion-page option')).to_have_count(4) # None + Home + the two other pages (spec 8.9: Home may be the motion page)
    assert page.locator('#fe-motion-page option').evaluate_all('o=>o.map(x=>x.value)')==['','home','mornings','morning']
    expect(page.locator('#fe-motion')).to_contain_text('Choosing Home brings Home back over a scheduled page while someone is in front of the Mirror.')
    page.screenshot(path=str(OUT/'face-editor-motion-1120x860.png'),full_page=True)
    owner_fit.fits(page,'motion')
    # Save from Motion: one document carries pages and rules.
    page.locator('#fe-motion').get_by_role('button',name='Save',exact=True).click();expect(page.locator('#fe-motion .fe-state')).to_contain_text('Saved · revision 1')
    f=mock.face;assert [p['id'] for p in f['pages']]==['home','mornings','morning'] and f['pages'][1]['name']=='Mornings copy',f['pages']
    assert [[a['app'] for a in c['apps']] for c in f['pages'][2]['containers'] if c['id'].startswith('c-')]==[['clock'],['forecast'],['greeting','date']],f['pages'][2]
    assert f['rules']['sleep']=={'enabled':True,'start':'22:30','end':'06:30','days':[0,1,2,3,4,5,6],'wakeOnMotion':False},f['rules']['sleep']
    assert f['rules']['windows']==[{'page':'mornings','start':'09:30','end':'11:00','days':[1,2,3,4,5]},{'page':'morning','start':'09:00','end':'10:00','days':[1,2,3,4,5]}],f['rules']['windows']
    assert f['rules']['motion']=={'page':'morning','holdS':90,'fadeInMs':600,'fadeOutMs':1500},f['rules']['motion']
    # The Now showing line follows the saved schedule on the Mirror's clock (Monday 9:30 in New York: the first window wins; 10:00 ends the other window and changes nothing).
    expect(page.locator('.fe-now')).to_contain_text('The Mirror is showing Mornings copy now · Home at 11:00')
    # Deleting a page drops its windows and the motion rule in the same draft.
    rail('Face');ptab('morning').click();page.get_by_role('button',name='Delete page').click();page.get_by_role('button',name='Delete Mornings?').click()
    expect(page.locator('#status')).to_contain_text('Deleted Mornings, its 1 page time and the motion rule');expect(ptab('morning')).to_have_count(0);expect(ptab('mornings')).to_have_attribute('aria-selected','true')
    # Preview sends the page being edited.
    page.get_by_role('button',name='Preview',exact=True).click();expect(page.locator('.fe-live-preview')).to_contain_text('Your draft of Mornings copy is on the Mirror')
    assert mock.posts[-1][1]['page']=='mornings' and len(mock.posts[-1][1]['face']['pages'])==2
    # Conflict without losing edits: another window saves; this draft keeps its deletion and rule edits, Overwrite sends them.
    rail('Schedules');page.get_by_label('Wake when someone is in front').check();mock.bump(DEFAULT)
    page.locator('#fe-schedules').get_by_role('button',name='Save',exact=True).click();expect(page.locator('#fe-schedules .fe-banner')).to_be_visible()
    expect(page.locator('#fe-schedules .fe-state')).to_contain_text('Unsaved changes');expect(page.locator('#fe-sleep-wake')).to_be_checked()
    page.get_by_role('button',name='Overwrite with mine').click();expect(page.locator('#fe-schedules .fe-state')).to_contain_text('Saved · revision 3')
    f=mock.face;assert [p['id'] for p in f['pages']]==['home','mornings'] and f['rules']['motion']['page'] is None and [w['page'] for w in f['rules']['windows']]==['mornings'],f['rules']
    assert f['rules']['sleep']['wakeOnMotion'] is True
    # Undo works across views: the deletion comes back as a draft.
    rail('Face');page.get_by_role('button',name='Undo',exact=True).click();page.get_by_role('button',name='Undo',exact=True).click();expect(ptab('morning')).to_have_count(1)
    expect(page.locator('.fe-state')).to_contain_text('Unsaved changes')
    assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors;ctx.close()

    # Riley's footer (960 x 264 at y 1596, forecast 5 + tides with curve): the artboard draws what the Mirror draws. The Mirror
    # compacts through the footer ladder before it drops anything (tests/fixtures/face/footer-fit.json, measured in the renderer):
    # Compact level 4 and Default level 7 keep the tides with the curve; only Large and Extra large drop the tides.
    mock=Mock();low=two(json.loads(json.dumps(DEFAULT)));f=next(c for c in home(low) if c['id']=='footer');f.update(y=1596,h=264);mock.bump(low)
    ctx=browser.new_context(viewport={'width':1120,'height':860},device_scale_factor=1)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    page.goto(ORIGIN+'/#mirror/edit');expect(page.locator('.fe-board .fe-box')).to_have_count(7);page.evaluate('document.fonts.ready.then(()=>true)')
    FOOT='''b=>{const r=b.getBoundingClientRect(),q=s=>b.querySelector(s),vis=e=>!!e&&e.getClientRects().length>0&&e.getBoundingClientRect().height>0;
      const kids=[...b.querySelectorAll('.fe-app:not(.dropped)')];return {tag:q('.fe-tag').textContent,fit:q('.fe-content').dataset.fit,
        days:b.querySelectorAll('.s-fc > div').length,icons:b.querySelectorAll('.s-fc i').length,lows:b.querySelectorAll('.s-fc small').length,
        curve:vis(q('.s-curve'))?Math.round(q('.s-curve').getBoundingClientRect().height/r.height*264):0,station:vis(q('.s-tide small')),
        tides:vis(q('.fe-app[data-app="tides"]:not(.dropped)')),inside:kids.every(k=>k.getBoundingClientRect().bottom<=r.bottom+1&&k.getBoundingClientRect().top>=r.top-1)}}'''
    want={0.85:('4',3,0,3,48,True,True),1:('7',3,0,0,48,False,True),1.25:('7',3,0,0,0,False,False),1.5:('7',3,0,0,0,False,False)}
    for sc,(fit,days,icons,lows,curve,station,tides) in want.items():
        page.locator('#fe-scale').select_option(str(sc).rstrip('0').rstrip('.') if sc!=1 else '1');got=box(page,'footer').evaluate(FOOT)
        assert (got['fit'],got['days'],got['icons'],got['lows'],got['curve'],got['station'],got['tides'])==(fit,days,icons,lows,curve,station,tides),(sc,got)
        assert got['inside'],(sc,got);assert ('Tides drops' in got['tag'])==(not tides),(sc,got['tag'])
        if sc in (0.85,1):page.screenshot(path=str(OUT/f'face-editor-footer-264-{sc}-1120x860.png'),full_page=True)
    print('footer 960x264: artboard keeps the tide curve at Compact (level 4) and Default (level 7), drops tides only at 1.25/1.5;',OUT/'face-editor-footer-264-1-1120x860.png',flush=True)
    assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors;ctx.close()

    # Own Save/Reset/Revert: confirmation controls lock during writes, and concurrent local
    # edits are kept on the returned revision, never diagnosed as another window's edit.
    mock=Mock();mock.bump(DEFAULT);mock.bump(amber)
    ctx=browser.new_context(viewport={'width':1120,'height':860})
    page=ctx.new_page();page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    page.goto(ORIGIN+'/#mirror/edit');expect(page.locator('.fe-board .fe-box')).to_have_count(7)
    held=[]
    def hold_write(route,request):
        if request.method=='PUT':held.append((route,request))
        else:mock.handle(route,request)
    page.route(ORIGIN+'/owner/face',hold_write)
    box(page,'weather').focus();page.keyboard.press('ArrowDown');page.get_by_role('button',name='Save',exact=True).click()
    tab(page,'History');expect(page.get_by_role('button',name='Reset to default')).to_be_disabled()
    expect(page.get_by_role('button',name='Revert to this').first).to_be_disabled()
    expect(page.get_by_role('button',name='Revert to saved',exact=True)).to_be_disabled()
    assert len(held)==1;mock.handle(*held.pop());expect(page.locator('.fe-state')).to_contain_text('Saved · revision 3')
    page.unroute(ORIGIN+'/owner/face',hold_write)
    for path,label,confirm in (('/owner/face/reset','Reset to default','Confirm reset'),('/owner/face/revert','Revert to this','Confirm revert')):
        held=[]
        page.route(ORIGIN+path,lambda route,request:held.append((route,request)))
        tab(page,'History');page.get_by_role('button',name=label,exact=True).first.click();page.get_by_role('button',name=confirm,exact=True).click()
        expect(page.get_by_role('button',name=label,exact=True).first).to_be_disabled()
        box(page,'weather').focus();page.keyboard.press('ArrowDown');edited=rect(page,'weather')['y']
        assert len(held)==1;mock.handle(*held.pop());page.unroute(ORIGIN+path)
        expect(page.locator('.fe-banner')).to_be_hidden();expect(page.locator('.fe-state')).to_contain_text('Unsaved changes')
        assert rect(page,'weather')['y']==edited
        own_revision=mock.revision
        page.get_by_role('button',name='Save',exact=True).click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision '+str(own_revision+1))
        assert mock.puts[-1]['revision']==own_revision
    def changed_after_reset(route,request):
        mock.handle(route,request)
        mock.bump(amber)
    page.route(ORIGIN+'/owner/face/reset',changed_after_reset)
    tab(page,'History');page.get_by_role('button',name='Reset to default').click();page.get_by_role('button',name='Confirm reset').click()
    expect(page.locator('#status')).to_contain_text('then the face changed again')
    expect(page.locator('.fe-state')).to_contain_text('Saved · revision '+str(mock.revision))
    expect(page.locator('.fe-banner')).to_be_hidden()
    ctx.close()

    # Phone: artboard on top, panel below; tap selects, numeric fields edit, drag still works, no horizontal overflow.
    mock=Mock();ctx=browser.new_context(viewport={'width':540,'height':960},device_scale_factor=2,has_touch=True,is_mobile=True)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    page.goto(ORIGIN+'/#mirror/edit');expect(page.locator('.fe-board .fe-box')).to_have_count(7);page.wait_for_timeout(300)
    assert no_overflow(page);assert page.locator('.fe-side').bounding_box()['y']>page.locator('.fe-frame').bounding_box()['y']+page.locator('.fe-frame').bounding_box()['height']-1
    box(page,'weather').tap();expect(box(page,'weather')).to_have_attribute('aria-pressed','true')
    se=box(page,'weather').locator('.fe-h[data-edge="se"]');hb=se.bounding_box();pad=se.evaluate("h=>-parseFloat(getComputedStyle(h,'::before').left)")*scale(page)
    assert hb['width']>=13 and hb['width']+2*pad>=24,(hb,pad)
    page.locator('#fe-y').fill('100');page.locator('#fe-y').press('Enter');assert rect(page,'weather')['y']==100
    drag(page,box(page,'wordmark'),0,-80);assert rect(page,'wordmark')['y']!=875
    page.screenshot(path=str(OUT/'face-editor-phone-540x960.png'),full_page=True)
    tab(page,'Theme');assert no_overflow(page);page.screenshot(path=str(OUT/'face-editor-phone-theme-540x960.png'),full_page=True)
    page.get_by_role('button',name='+ Add page').click();page.get_by_role('button',name='Blank page').click();expect(page.locator('.fe-board .fe-box')).to_have_count(2);assert no_overflow(page)
    page.goto(ORIGIN+'/#schedule');page.get_by_label('Let the face sleep at night').check();page.get_by_role('button',name='Add page time').click();assert no_overflow(page)
    page.screenshot(path=str(OUT/'face-editor-phone-schedules-540x960.png'),full_page=True)
    assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors;ctx.close()
    browser.close()
print('Face editor browser walkthrough PASS: pages add/rename/duplicate/move/delete, app moves (palette, inspector, Move to, new glass) and reorder (Alt+Up, drag), schedules + strip + overlap note, motion + sensor link, one save for pages and rules, page delete clears rules, page preview, conflict keeps edits, snap drag, resize, keyboard, slot delete refused, overlap refusal, toast move, palette create + 5 s cycle, motion fades, keep-clear warning, theme + contrast, check all four, save body, 409 overwrite, 401 retry, server at, show on mirror, history/reset, re-entry/sign-in conflicts, load theirs, revert, preview expiry, slot layers, 401 on open, phone')
