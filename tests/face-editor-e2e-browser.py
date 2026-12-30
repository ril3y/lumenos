"""Face editor end to end (spec 4.5, 4.6, 6, 7; section 15): the owner-site editor against the REAL control runtime, then the
renderer fed the document the server stored. Local synthetic HTTPS only: never calls PAM, a device or the network.

  python3 tests/face-editor-e2e-browser.py [--ui DIR] [--out DIR]

1. Editor -> server: signs in to a real runtime.create_app (synthetic password helper, self-signed TLS, as control-site-browser.py),
   opens Face, moves the clock box, adds a cycling 5 s box with two apps and 1.5 s motion fades, moves the toast area and saves.
   The stored row in control.sqlite, GET /owner/face, and the kiosk path (real create_kiosk_app on a Unix socket, proxied by the
   real lumenos-web /api/display and /api/face) must all carry exactly that document: schema 2 with ?schema=2 (API4: revision 1, face_tag
   r1), and without a query (API3) the schema-1 projection of the page the server's schedule resolves, under an opaque r-tag.
   Then a real 409 (another window saved) and a real containers_overlap {error, at} refusal, both rendered by the editor.
2. Server -> renderer (needs the UI tree; default: the sibling lumenos-ui-face-editor-claude worktree): serves the UI, routes
   /api/display and /api/face to the replies the real kiosk path gave, and checks the saved rects (at u=1 and u=0.5), cycling
   at about 5 s, presence-driven 1.5 s fades, the moved toast lane receiving a toast and the agent foreground in its slot."""
import argparse
import asyncio
import importlib.machinery
import importlib.util
import json
import os
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import types
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from aiohttp import web
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
import runtime as R
import face as FACE
ap=argparse.ArgumentParser();ap.add_argument('--ui',type=Path,default=Path(os.environ.get('LUMENOS_UI_ROOT',ROOT.parent/'lumenos-ui-face-editor-claude')))
ap.add_argument('--out',type=Path,default=Path('/tmp/claude-1000/s/242846329742/scratchpad/face/integrate'));A=ap.parse_args();A.out.mkdir(parents=True,exist_ok=True)
loader=importlib.machinery.SourceFileLoader('lumenos_web',str(ROOT/'services/lumenos-kiosk/lumenos-web'))
WEB=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(WEB)
# The production proxy insists the socket peer is the lumenos-control user; here the runtime runs as us.
WEB.pwd=types.SimpleNamespace(getpwnam=lambda name:types.SimpleNamespace(pw_uid=os.getuid()))
class FakeAuth:
    async def check(self,password=None):return 'synthetic' if password in (None,'synthetic-password') else None
INIT="window.__csp=[];document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));"
def box(page,id):return page.locator(f'.fe-board .fe-box[data-id="{id}"]')
def rect(page,id):return box(page,id).evaluate("b=>Object.fromEntries(['x','y','w','h'].map(k=>[k,Number(b.style.getPropertyValue('--'+k))]))")
def scale(page):return float(page.locator('.fe-frame').evaluate("f=>getComputedStyle(f).getPropertyValue('--preview-scale')"))
def tab(page,name):page.get_by_role('tab',name=name,exact=True).click()
def C(doc,id):return next(c for c in (doc['pages'][0]['containers'] if doc.get('schema')==2 else doc['containers']) if c['id']==id)
import re

def editor(origin,base,sock,web_port):
    kiosk=lambda path:json.loads(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{web_port}{path}',headers={'Host':'127.0.0.1:8080'}),timeout=5).read())
    stored=lambda:sqlite3.connect(f'file:{base}/control.sqlite?mode=ro',uri=True).execute('SELECT revision,value FROM face WHERE id=1').fetchone()
    assert stored()==(0,None) and kiosk('/api/display?schema=2')['face_tag']=='r0' and kiosk('/api/face?schema=2')['tag']=='r0'
    legacy=kiosk('/api/face');assert re.fullmatch(r'r[0-9]{1,12}',legacy['tag']) and legacy['tag']==kiosk('/api/display')['face_tag'] and legacy['face']['schema']==1
    with sync_playwright()as p:
        browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':1120,'height':860},ignore_https_errors=True);errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.add_init_script(INIT)
        puts=[];replies=[];page.on('request',lambda r:puts.append(r)if r.method=='PUT'and r.url.endswith('/owner/face')else None)
        page.on('response',lambda r:replies.append((r.status,r.json()))if r.request.method=='PUT'and r.url.endswith('/owner/face')else None)
        page.goto(origin);page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
        page.wait_for_selector('#owner:not([hidden])');page.get_by_role('link',name='Mirror',exact=True).click();page.get_by_role('link',name='edit layout Opens the layout editor').click() # the editor is the Mirror page's edit tile
        expect(page.locator('.fe-board .fe-box')).to_have_count(7);page.evaluate('document.fonts.ready.then(()=>true)')
        expect(page.locator('.fe-note[data-tone="warn"]')).to_have_count(0)
        # Move the clock box (now) down two columns' worth of rhythm with Shift+Arrow (82 px each).
        box(page,'now').focus();page.keyboard.press('Shift+ArrowDown');page.keyboard.press('Shift+ArrowDown')
        assert rect(page,'now')=={'x':60,'y':224,'w':410,'h':380},rect(page,'now')
        # A new box with two apps: free forecast and tides (delete footer), drop forecast on the glass, tides onto it.
        box(page,'footer').focus();page.keyboard.press('Delete');expect(box(page,'footer')).to_have_count(0)
        tab(page,'Widgets');s=scale(page);page.locator('.fe-pal[data-app="forecast"]').drag_to(page.locator('.fe-board'),target_position={'x':540*s,'y':1660*s})
        expect(box(page,'c-1')).to_have_count(1);page.locator('.fe-pal[data-app="tides"]').drag_to(box(page,'c-1'))
        expect(box(page,'c-1').locator('.fe-app')).to_have_count(2);tab(page,'Box')
        page.locator('#fe-mode').select_option('cycle');page.locator('#fe-dwell').fill('5');page.locator('#fe-dwell').press('Enter')
        page.locator('#fe-when').select_option('presence')
        for f in ('#fe-fadein','#fe-fadeout'):page.locator(f).fill('1.5');page.locator(f).press('Tab')
        expect(box(page,'c-1').locator('.fe-tag')).to_contain_text('cycles 5 s');expect(box(page,'c-1').locator('.fe-tag')).to_contain_text('on motion')
        # Move the toast area by drag (system slots may overlap), then pin it exactly with the numeric field.
        bb=box(page,'toasts').bounding_box();x,y=bb['x']+bb['width']/2,bb['y']+bb['height']/2
        page.mouse.move(x,y);page.mouse.down();page.mouse.move(x,y+600*s,steps=12);page.mouse.up();assert rect(page,'toasts')['y']>460,rect(page,'toasts')
        tab(page,'Box');page.locator('#fe-y').fill('1196');page.locator('#fe-y').press('Enter')
        assert rect(page,'toasts')=={'x':470,'y':1196,'w':550,'h':240},rect(page,'toasts')
        page.screenshot(path=str(A.out/'editor-draft-1120x860.png'),full_page=True)
        page.get_by_role('button',name='Save',exact=True).click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision 1')
        sent=json.loads(puts[-1].post_data);assert set(sent)=={'revision','face'} and sent['revision']==0,sent.keys()
        doc=sent['face'];assert doc['schema']==2 and replies[-1]==(200,{'revision':1,'warnings':[]}),replies[-1]
        assert C(doc,'now')=={**C(doc,'now'),'x':60,'y':224,'w':410,'h':380} and C(doc,'toasts')['y']==1196
        c1=C(doc,'c-1');assert c1['mode']=='cycle' and c1['cycle']['dwellS']==5 and [a['app']for a in c1['apps']]==['forecast','tides'],c1
        assert c1['visibility']=={'when':'presence','holdS':30,'fadeInMs':1500,'fadeOutMs':1500,'onUnknown':'show'},c1
        # Stored exactly: the sqlite row, the owner read and the kiosk path, with a new tag.
        revision,value=stored();assert revision==1 and json.loads(value)==doc and value==FACE.canonical(doc),(revision,value)
        view=page.request.get(origin+'/owner/face',headers={'Origin':origin}).json();assert view['revision']==1 and view['face']==doc and not view['isDefault'],view['revision']
        assert [h['revision']for h in view['history']]==[1],view['history']
        disp=kiosk('/api/display?schema=2');served=kiosk('/api/face?schema=2');assert disp['face_tag']=='r1' and served=={'tag':'r1','face':doc,'expires_in_ms':None},(disp.get('face_tag'),served.get('tag'))
        old=kiosk('/api/face');assert old['face']==FACE.project(doc,'home') and old['tag']!=legacy['tag'] and old['tag']==kiosk('/api/display')['face_tag'],old['tag'] # API3: the Home projection, new tag
        (A.out/'saved-face.json').write_text(json.dumps({'display':disp,'face':served},indent=1,sort_keys=True))
        # 409 from the real server: another window saves (same session, real CSRF and Origin), then this draft's Save conflicts.
        csrf=page.request.get(origin+'/owner/state',headers={'Origin':origin}).json()['csrf'];other=json.loads(json.dumps(doc));other['theme']['preset']='amber'
        r=page.request.put(origin+'/owner/face',headers={'Origin':origin,'X-CSRF-Token':csrf,'Content-Type':'application/json'},data=json.dumps({'revision':1,'face':other}))
        assert r.status==200 and r.json()['revision']==2,(r.status,r.text())
        box(page,'wordmark').focus();page.keyboard.press('ArrowUp');page.get_by_role('button',name='Save',exact=True).click()
        expect(page.locator('.fe-banner')).to_be_visible();expect(page.locator('#status')).to_contain_text('changed in another window')
        assert replies[-1]==(409,{'error':'face_revision_changed'}),replies[-1];assert stored()[0]==2 and json.loads(stored()[1])['theme']['preset']=='amber'
        page.screenshot(path=str(A.out/'editor-409-1120x860.png'),full_page=True)
        page.get_by_role('button',name='Overwrite with mine').click();expect(page.locator('.fe-state')).to_contain_text('Saved · revision 3')
        assert json.loads(puts[-1].post_data)['revision']==2 and json.loads(stored()[1])['theme']['preset']=='scene' and kiosk('/api/display?schema=2')['face_tag']=='r3'
        # Overlap refusal from the real server. The editor's own validator never lets an overlap reach Save, so the wire body
        # is altered in flight (weather slid onto the now box); the refusal and its `at` are the server's, rendered by the editor.
        def overlap(route,request):
            body=json.loads(request.post_data);C(body['face'],'weather')['x']=400;route.continue_(post_data=json.dumps(body))
        page.route(origin+'/owner/face',lambda route,request:overlap(route,request)if request.method=='PUT'else route.continue_())
        box(page,'wordmark').focus();page.keyboard.press('ArrowUp');page.get_by_role('button',name='Save',exact=True).click()
        expect(page.locator('#status')).to_contain_text('weather: Boxes can’t overlap');assert replies[-1]==(400,{'error':'containers_overlap','at':'pages[0].containers[3]'}),replies[-1]
        expect(box(page,'weather')).to_have_attribute('aria-pressed','true');tab(page,'Box');expect(page.locator('#fe-x')).to_have_attribute('aria-invalid','true')
        assert stored()[0]==3,'refused: nothing stored';page.unroute(origin+'/owner/face')
        page.screenshot(path=str(A.out/'editor-overlap-1120x860.png'),full_page=True)
        assert page.evaluate('window.__csp')==[],page.evaluate('window.__csp');assert not errors,errors;browser.close()
    print('editor -> real server PASS: moved clock box, 5 s cycle box with 1.5 s motion fades, moved toasts, saved r1 stored exactly (sqlite, /owner/face, kiosk /api/display + /api/face), real 409 + overwrite, real containers_overlap {error, at} rendered')
    return disp,served

def renderer(disp,served):
    """The UI's own Kiosk harness (fake clock, mocked feeds) with /api/display and /api/face set to the real kiosk replies."""
    loader=importlib.machinery.SourceFileLoader('face_parity',str(A.ui/'tests/face-parity-browser.py'))
    P=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(P)
    doc=served['face'];tag=disp['face_tag'];server=P.serve()
    try:
        with sync_playwright()as p:
            browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            k=P.Kiosk(browser,server.server_port,1,[],face=(tag,doc),state={'presenceStatus':'fresh','presenceAge':2,'source':'camera'});pg=k.page;k.settle()
            assert pg.evaluate("document.documentElement.getAttribute('data-face')")==tag and k.face_requests==1
            placed=[c for c in doc['pages'][0]['containers'] if c['apps'][0]['app'] not in ('agent-main','toasts','keep-clear')]
            def at(u,ox=0,oy=0):
                for c in placed:
                    b=pg.locator(f'[data-box="{c["id"]}"]').bounding_box();want=(ox+c['x']*u,oy+c['y']*u,c['w']*u,c['h']*u)
                    assert all(abs(a-w)<=1 for a,w in zip((b['x'],b['y'],b['width'],b['height']),want)),(c['id'],b,want)
            at(1);assert pg.locator('[data-box="keep-clear"]').count()==0
            clock=pg.locator('#clock').bounding_box();assert abs(clock['y']-224)<=2 and pg.evaluate("!!document.getElementById('clock').closest('[data-box=now]')"),clock
            # Cycling: forecast <-> tides about every 5 s.
            active=lambda:pg.evaluate("[...document.querySelectorAll('[data-box=\"c-1\"] .face-app.on')].map(e=>e.dataset.app)")
            changes=[];last=active();t=0
            while len(changes)<3 and t<20000:
                k.run(250);t+=250;now=active()
                if now!=last:changes.append((t,now));last=now
            assert len(changes)==3 and all(len(a)==1 for _,a in changes),changes
            assert [a[0]for _,a in changes][:2]in(['tides','forecast'],['forecast','tides']),changes
            gaps=[changes[i+1][0]-changes[i][0]for i in range(2)];assert all(4500<=g<=5500 for g in gaps),gaps
            pg.screenshot(path=str(A.out/'render-saved-1080x1920.png'),animations='disabled')
            # Motion: presence goes absent (age 45 > hold 30): fade out over 1.5 s, then not composited; back in over 1.5 s.
            c1=pg.locator('[data-box="c-1"]');assert c1.evaluate("e=>e.classList.contains('shown')&&getComputedStyle(e).opacity==='1'")
            k.state['presenceAge']=45;k.run(3250)
            got=c1.evaluate("e=>[e.classList.contains('shown'),e.style.getPropertyValue('--fade-ms'),getComputedStyle(e).transitionDuration]");assert got==[False,'1500ms','1.5s'],got
            k.run(2000);assert c1.evaluate("e=>getComputedStyle(e).visibility")=='hidden','faded out: not composited'
            assert pg.locator('[data-box="now"]').evaluate("e=>e.classList.contains('shown')"),'always box stays'
            pg.screenshot(path=str(A.out/'render-absent-1080x1920.png'),animations='disabled')
            k.state['presenceAge']=1;k.run(3250)
            got=c1.evaluate("e=>[e.classList.contains('shown'),e.style.getPropertyValue('--fade-ms'),getComputedStyle(e).visibility]");assert got==[True,'1500ms','visible'],got
            # The moved toast lane receives a toast; the agent foreground lands in its slot (Main takes the larger side above the toasts).
            k.frame['entries']=[P.row('card','card','text','Sample card body.'),P.row('t1','toast',body='Sample toast')];k.frame['seq']+=1;k.run(2000)
            expect(pg.locator('.display-window')).to_have_count(2);lanes=k.boxes();toast=C(doc,'toasts');main=C(doc,'main')
            tl=lanes['.display-toast-lane'];ml=lanes['.display-placement-lane']
            assert tl and all(abs(a-b)<=1 for a,b in zip(tl,(toast['x'],toast['y'],toast['w'],toast['h']))),tl
            assert ml and abs(ml[0]-main['x'])<=1 and abs(ml[1]-main['y'])<=1 and abs(ml[2]-main['w'])<=1 and abs(ml[1]+ml[3]-(toast['y']-24))<=1,ml
            tw=pg.locator('.display-window[data-window-placement=toast]').bounding_box();assert tw['y']>=toast['y']-1 and tw['y']+tw['height']<=toast['y']+toast['h']+1,tw
            cw=pg.locator('.display-window[data-window-placement=card]').bounding_box();assert cw['y']>=ml[1]-1 and cw['y']+cw['height']<=ml[1]+ml[3]+1 and cw['x']>=ml[0]-1,cw
            assert pg.locator('[data-box="now"]').evaluate("e=>e.classList.contains('yield')"),'now box (inside the Main lane) yields to the foreground'
            pg.screenshot(path=str(A.out/'render-agent-1080x1920.png'),animations='disabled')
            # Scaled: the same document at a 540x960 viewport (u = 0.5) keeps every rect.
            k.frame['entries']=[];k.frame['seq']+=1;pg.set_viewport_size({'width':540,'height':960});k.run(2000);at(.5)
            k.frame['entries']=[P.row('t2','toast',body='Scaled toast')];k.frame['seq']+=1;k.run(2000)
            tl=k.boxes()['.display-toast-lane'];assert tl and all(abs(a-b*.5)<=1 for a,b in zip(tl,(toast['x'],toast['y'],toast['w'],toast['h']))),tl
            pg.screenshot(path=str(A.out/'render-scaled-540x960.png'),animations='disabled')
            assert not k.errors,k.errors;browser.close()
    finally:server.shutdown();server.server_close()
    print('server -> renderer PASS: saved rects at u=1 and u=0.5, 5 s cycle, presence 1.5 s fades, toast in the moved lane, foreground in the Main slot (larger side)')

with tempfile.TemporaryDirectory()as folder:
    base=Path(folder);key=base/'key.pem';cert=base/'cert.pem';ksock=base/'kiosk.sock'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
    sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
    ready=threading.Event();stop=threading.Event();failures=[]
    async def serve():
        control=R.Control(base,auth=FakeAuth());control.certificate_sha256='synthetic-test-fingerprint'
        runner=web.AppRunner(R.create_app(control,origin=origin,networks=['127.0.0.0/8']),access_log=None)
        local=web.AppRunner(R.create_kiosk_app(control,uid=os.getuid()),access_log=None)
        await runner.setup();await local.setup();await web.SockSite(runner,sock,ssl_context=ctx).start();await web.UnixSite(local,str(ksock)).start();ready.set()
        try:
            while not stop.is_set():await asyncio.sleep(.05)
        finally:await runner.cleanup();await local.cleanup();control.close()
    def thread():
        try:asyncio.run(serve())
        except BaseException as error:failures.append(error);ready.set()
    worker=threading.Thread(target=thread);worker.start();ready.wait(5)
    manifest=json.dumps({'version':'0.0.0-e2e','files':[]}).encode()
    proxy=ThreadingHTTPServer(('127.0.0.1',0),WEB.handler(base,manifest,b'receipt',control=lambda m,path,payload=None:WEB.control_request(m,path,payload,socket_path=str(ksock))))
    threading.Thread(target=proxy.serve_forever,daemon=True).start()
    try:
        assert not failures,failures
        disp,served=editor(origin,base,ksock,proxy.server_port)
    finally:stop.set();worker.join(5);proxy.shutdown();proxy.server_close()
    assert not failures,failures
if (A.ui/'tests/face-parity-browser.py').exists():renderer(disp,served)
else:print(f'renderer phase SKIPPED: no UI tree at {A.ui} (pass --ui)')
print('Face editor end-to-end PASS; evidence in',A.out)
