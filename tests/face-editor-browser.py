"""Owner-site face editor walkthrough (spec 7, 11). Serves the real site files and mocks the section 4.5 owner API with page.route.
Never calls PAM, a device or the network. Screenshots go to a temporary directory; set LUMENOS_EVIDENCE=1 to refresh
services/lumenos-control/evidence/face-editor-*.png deliberately (a plain test run never rewrites tracked artefacts)."""
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];SITE=ROOT/'services/lumenos-control/server/site';FIX=ROOT/'tests/fixtures/face'
OUT=ROOT/'services/lumenos-control/evidence' if os.environ.get('LUMENOS_EVIDENCE')=='1' else Path(tempfile.mkdtemp(prefix='face-editor-'));OUT.mkdir(exist_ok=True)
ORIGIN='https://mirror.test';CSRF='csrf-synthetic'
DEFAULT=json.loads((FIX/'valid/default.json').read_text());CATALOG=json.loads((FIX/'catalog.json').read_text())
HEADERS={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
  'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
  'Permissions-Policy':'camera=(), microphone=(), geolocation=()'}
STATIC={'/':('index.html','text/html'),'/owner.js':('owner.js','text/javascript'),'/owner.css':('owner.css','text/css'),'/qrcode.js':('qrcode.js','text/javascript'),'/manrope.woff2':('manrope.woff2','font/woff2'),
  '/face.js':('face.js','text/javascript'),'/face-model.js':('face-model.js','text/javascript'),'/face.css':('face.css','text/css')}

def canon(v):return json.loads(json.dumps(v,sort_keys=True)) # the server replies canonical (sorted) JSON
class Mock:
    def __init__(s):s.revision=0;s.face=None;s.history=[];s.faces={};s.puts=[];s.posts=[];s.authed=True;s.fail401=0;s.next400=None;s.preview=0;s.previewS=120
    def view(s):return {'revision':s.revision,'isDefault':s.face is None,'face':canon(s.face or DEFAULT),'default':canon(DEFAULT),'catalog':CATALOG,'history':s.history[-10:],
        'preview':{'active':s.preview>time.time(),'expiresInS':max(0,int(s.preview-time.time()))},'warnings':[]}
    def bump(s,face):s.revision+=1;s.face=face;s.faces[s.revision]=face;s.history.append({'revision':s.revision,'ts':1766300000+s.revision*60})
    def handle(s,route,request):
        path=urlparse(request.url).path;m=request.method
        def reply(status,value):route.fulfill(status=status,headers={**HEADERS,'Content-Type':'application/json'},body=json.dumps(value))
        if m=='GET' and path in STATIC:name,ctype=STATIC[path];return route.fulfill(status=200,headers={**HEADERS,'Content-Type':ctype},body=(SITE/name).read_bytes())
        if path=='/owner/login' and m=='POST':s.authed=True;return reply(200,{'csrf':CSRF})
        if path=='/owner/logout' and m=='POST':s.authed=False;return reply(200,{})
        if not s.authed:return reply(401,{'error':'owner_session_expired'})
        if path=='/owner/state':return reply(200,{'csrf':CSRF,'keys':[],'revision':1,'settings':{'units':'F','idleSleepSec':300,'textScale':1},'api_url':ORIGIN+'/v1','certificate_sha256':'synthetic','capabilities':{},'face':{'connected':True,'showing':[]}})
        if path=='/owner/face' and m=='GET':return reply(200,s.view())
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
            if path=='/owner/face/preview':assert set(body)=={'face'};s.preview=time.time()+s.previewS;return reply(200,{'expiresInS':s.previewS})
            if path=='/owner/face/preview/clear':s.preview=0;return reply(200,{})
        return reply(404,{'error':'route_not_found'})

def box(page,id):return page.locator(f'.fe-board .fe-box[data-id="{id}"]')
def rect(page,id):return box(page,id).evaluate("b=>Object.fromEntries(['x','y','w','h'].map(k=>[k,Number(b.style.getPropertyValue('--'+k))]))")
def scale(page):return float(page.locator('.fe-frame').evaluate("f=>getComputedStyle(f).getPropertyValue('--preview-scale')"))
def drag(page,loc,dx,dy,steps=12,at=None):
    bb=loc.bounding_box();s=scale(page);x,y=(bb['x']+bb['width']/2,bb['y']+bb['height']/2) if at is None else at
    page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+dx*s,y+dy*s,steps=steps);page.mouse.up()
def handle(page,id,edge):
    loc=box(page,id).locator(f'.fe-h[data-edge="{edge}"]');bb=loc.bounding_box();return (bb['x']+bb['width']/2,bb['y']+bb['height']/2)
def no_overflow(page):return page.evaluate('document.documentElement.scrollWidth<=innerWidth')
def tab(page,name):page.get_by_role('tab',name=name,exact=True).click()
INIT="window.__csp=[];document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));"

with sync_playwright() as p:
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
    # Desktop: the full walkthrough.
    mock=Mock();ctx=browser.new_context(viewport={'width':1120,'height':860},device_scale_factor=1)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    page.goto(ORIGIN+'/#face');expect(page.locator('.fe-board .fe-box')).to_have_count(7)
    expect(page.get_by_role('link',name='Face',exact=True)).to_have_attribute('aria-current','page')
    page.evaluate('document.fonts.ready.then(()=>true)');page.wait_for_timeout(300)
    expect(page.locator('.fe-note[data-tone="warn"]')).to_contain_text('now crosses a keep-clear zone')
    assert page.locator('.fe-board').evaluate("b=>getComputedStyle(b).transform")!='none'
    assert abs(scale(page)-min(page.locator('.fe-stagewrap').evaluate('e=>e.clientWidth')/1080,(860-120)/1920))<0.01
    page.screenshot(path=str(OUT/'face-editor-default-1120x860.png'),full_page=True)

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
    drag(page,box(page,'weather'),-400,0,steps=20);r=rect(page,'weather');assert r['x']==530,r
    expect(page.locator('#status')).to_contain_text('can’t overlap')
    assert page.locator('.fe-note[data-tone="error"]').count()==0
    # The toast area moves over ordinary boxes; slots may overlap.
    drag(page,box(page,'toasts'),0,900);r=rect(page,'toasts');assert r['y']>=1300 and r['y']+r['h']<=1860,r
    assert page.locator('.fe-note[data-tone="error"]').count()==0
    page.screenshot(path=str(OUT/'face-editor-edited-1120x860.png'),full_page=True)

    # New container: free forecast and tides, drop forecast on the glass, drop tides on it, cycle every 5 s.
    box(page,'footer').focus();page.keyboard.press('Delete');expect(box(page,'footer')).to_have_count(0)
    tab(page,'Apps');expect(page.locator('.fe-pal[data-app="forecast"]')).to_have_attribute('aria-disabled','false')
    expect(page.locator('.fe-pal[data-app="clock"]')).to_have_attribute('aria-disabled','true')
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
    page.locator('#fe-presence').select_option('absent');expect(content).to_have_class(re.compile(r'\boff\b'))
    assert content.evaluate("c=>getComputedStyle(c).transitionDuration").startswith('3s'),content.evaluate("c=>getComputedStyle(c).transitionDuration")
    page.wait_for_timeout(1200);mid=float(content.evaluate("c=>getComputedStyle(c).opacity"));assert 0.2<mid<0.9,mid
    page.wait_for_timeout(2200);assert content.evaluate("c=>getComputedStyle(c).visibility")=='hidden'
    assert box(page,'now').locator('.fe-content').evaluate("c=>getComputedStyle(c).opacity")=='1'
    page.locator('#fe-presence').select_option('present');assert content.evaluate("c=>getComputedStyle(c).transitionDuration").startswith('1.5s')
    page.wait_for_timeout(1700);assert content.evaluate("c=>getComputedStyle(c).opacity")=='1'
    page.screenshot(path=str(OUT/'face-editor-cycle-motion-1120x860.png'),full_page=True)

    # Keep-clear guide: placing one across the wordmark is a yellow warning, not a refusal.
    tab(page,'Apps');page.locator('.fe-pal[data-app="keep-clear"]').click();expect(box(page,'c-2')).to_have_attribute('data-kind','guide')
    expect(page.locator('.fe-note[data-tone="warn"]').filter(has_text='wordmark crosses a keep-clear zone')).to_have_count(1)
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
    ids=[c['id'] for c in body['face']['containers']];assert 'footer' not in ids and {'c-1','c-2'}<=set(ids),ids
    c1=next(c for c in body['face']['containers'] if c['id']=='c-1')
    assert c1['mode']=='cycle' and c1['cycle']['dwellS']==5 and [a['app'] for a in c1['apps']]==['forecast','tides'],c1
    assert c1['visibility']=={'when':'presence','holdS':30,'fadeInMs':1500,'fadeOutMs':3000,'onUnknown':'show'},c1
    assert next(c for c in body['face']['containers'] if c['id']=='toasts')['y']>=1300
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
    expect(page.locator('.fe-state')).to_contain_text('Saved · revision 4');assert next(c for c in mock.face['containers'] if c['id']=='wordmark')['y']==mock.puts[-2]['face']['containers'][1]['y']
    # A server 400 `at` highlights the same field.
    mock.next400={'error':'face_rect_invalid','at':'containers[3].w'};box(page,'wordmark').focus();page.keyboard.press('ArrowUp');page.get_by_role('button',name='Save',exact=True).click()
    expect(page.locator('#fe-w')).to_have_attribute('aria-invalid','true');expect(box(page,'weather')).to_have_attribute('aria-pressed','true')
    # Preview: POST preview and a countdown; Clear.
    page.get_by_role('button',name='Preview',exact=True).click();expect(page.locator('.fe-live-preview')).to_be_visible();expect(page.locator('.fe-count')).to_have_text(re.compile(r'^[12]:\d\d$'))
    assert mock.posts[-1][0]=='/owner/face/preview' and set(mock.posts[-1][1])=={'face'}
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
    rail=lambda name:page.get_by_role('link',name=name,exact=True).click()
    amber=json.loads(json.dumps(DEFAULT));amber['theme']['preset']='amber'
    page.goto(ORIGIN+'/#face');expect(page.locator('.fe-board .fe-box')).to_have_count(7)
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
    assert mock.puts[-1]['revision']==3 and next(c for c in mock.face['containers'] if c['id']=='weather')['y']==76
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
    rail('Home');mock.authed=False;rail('Face');expect(page.locator('#login')).to_be_visible();expect(page.locator('#status')).to_contain_text('Sign in again')
    page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
    expect(page.locator('.fe-board .fe-box')).to_have_count(7);expect(page.locator('#fe')).not_to_have_attribute('aria-busy','true')
    assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors;ctx.close()

    # Riley's footer (960 x 264 at y 1596, forecast 5 + tides with curve): the artboard draws what the Mirror draws. The Mirror
    # compacts through the footer ladder before it drops anything (tests/fixtures/face/footer-fit.json, measured in the renderer):
    # Compact level 4 and Default level 7 keep the tides with the curve; only Large and Extra large drop the tides.
    mock=Mock();low=json.loads(json.dumps(DEFAULT));f=next(c for c in low['containers'] if c['id']=='footer');f.update(y=1596,h=264);mock.bump(low)
    ctx=browser.new_context(viewport={'width':1120,'height':860},device_scale_factor=1)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    page.goto(ORIGIN+'/#face');expect(page.locator('.fe-board .fe-box')).to_have_count(7);page.evaluate('document.fonts.ready.then(()=>true)')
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

    # Phone: artboard on top, panel below; tap selects, numeric fields edit, drag still works, no horizontal overflow.
    mock=Mock();ctx=browser.new_context(viewport={'width':540,'height':960},device_scale_factor=2,has_touch=True,is_mobile=True)
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT);page.route(ORIGIN+'/**',mock.handle)
    page.goto(ORIGIN+'/#face');expect(page.locator('.fe-board .fe-box')).to_have_count(7);page.wait_for_timeout(300)
    assert no_overflow(page);assert page.locator('.fe-side').bounding_box()['y']>page.locator('.fe-frame').bounding_box()['y']+page.locator('.fe-frame').bounding_box()['height']-1
    box(page,'weather').tap();expect(box(page,'weather')).to_have_attribute('aria-pressed','true')
    se=box(page,'weather').locator('.fe-h[data-edge="se"]');hb=se.bounding_box();pad=se.evaluate("h=>-parseFloat(getComputedStyle(h,'::before').left)")*scale(page)
    assert hb['width']>=13 and hb['width']+2*pad>=24,(hb,pad)
    page.locator('#fe-y').fill('100');page.locator('#fe-y').press('Enter');assert rect(page,'weather')['y']==100
    drag(page,box(page,'wordmark'),0,-80);assert rect(page,'wordmark')['y']!=875
    page.screenshot(path=str(OUT/'face-editor-phone-540x960.png'),full_page=True)
    tab(page,'Theme');assert no_overflow(page);page.screenshot(path=str(OUT/'face-editor-phone-theme-540x960.png'),full_page=True)
    assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors;ctx.close()
    browser.close()
print('Face editor browser walkthrough PASS: snap drag, resize, keyboard, slot delete refused, overlap refusal, toast move, palette create + 5 s cycle, motion fades, keep-clear warning, theme + contrast, check all four, save body, 409 overwrite, 401 retry, server at, show on mirror, history/reset, re-entry/sign-in conflicts, load theirs, revert, preview expiry, slot layers, 401 on open, phone')
