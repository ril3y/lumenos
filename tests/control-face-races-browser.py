"""Real owner routes: old GETs cannot erase current state/drafts; server CAS stays authoritative."""
import argparse,asyncio,socket,ssl,subprocess,sys,tempfile,threading
from pathlib import Path
from aiohttp import web
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'services/lumenos-control/server'));import runtime as R
class Auth:
 async def check(self,password=None):return 'synthetic'if password in (None,'synthetic-password')else None
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);args=p.parse_args();args.out.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory()as folder:
  root=Path(folder);key=root/'key';cert=root/'cert'
  subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
  sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
  ready=threading.Event();stop=threading.Event();entered=threading.Event();state={'delay':0.};errors=[]
  @web.middleware
  async def delay(request,handler):
   hold=state['delay']if request.method=='GET'and request.path=='/owner/face'else 0
   old_error=bool(state.pop('error',False))if hold else False
   if hold:state['delay']=0.
   response=await handler(request)
   if hold:entered.set();await asyncio.sleep(hold)
   if old_error:return web.json_response({'error':'owner_session_expired'},status=401)
   return response
  async def serve():
   control=R.Control(root,auth=Auth(),utc=lambda:2000000000.)
   app=R.create_app(control,origin=origin,networks=['127.0.0.0/8']);app.middlewares.append(delay)
   runner=web.AppRunner(app,access_log=None);await runner.setup();await web.SockSite(runner,sock,ssl_context=ctx).start();ready.set()
   try:
    while not stop.is_set():await asyncio.sleep(.05)
   finally:await runner.cleanup();control.close()
  def thread():
   try:asyncio.run(serve())
   except BaseException as error:errors.append(error);ready.set()
  worker=threading.Thread(target=thread);worker.start();assert ready.wait(5)
  try:
   with sync_playwright()as pw:
    browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
    page=browser.new_page(ignore_https_errors=True,viewport={'width':1120,'height':900});js=[];page.on('pageerror',lambda e:js.append(str(e)))
    page.goto(origin+'/#mirror/edit');page.get_by_label('Mirror password',exact=True).fill('synthetic-password');page.get_by_role('button',name='Sign in',exact=True).click()
    name=page.get_by_label('Home page name',exact=True);expect(name).to_have_value('Home')
    def held():
     entered.clear();state['delay']=1.5
    def wait_entered():
     for _ in range(100):
      if entered.is_set():return
      page.wait_for_timeout(20)
     raise AssertionError('expected held face read')
    def remote_save(text):
     return page.evaluate('''async text=>{const s=await(await fetch('/owner/state')).json();const f=await(await fetch('/owner/face')).json();f.face.pages[0].name=text;const r=await fetch('/owner/face',{method:'PUT',headers:{'Content-Type':'application/json','X-CSRF-Token':s.csrf},body:JSON.stringify({revision:f.revision,face:f.face})});if(!r.ok)throw Error(await r.text());return r.json();}''',text)
    held();page.evaluate("location.hash='#schedule'");wait_entered();remote_save('New home')
    page.evaluate("location.hash='#mirror/edit'");expect(name).to_have_value('New home');page.wait_for_timeout(1800);expect(name).to_have_value('New home')
    held();state['error']=True;page.evaluate("location.hash='#schedule'");wait_entered()
    page.evaluate("location.hash='#mirror/edit'");expect(name).to_have_value('New home');page.wait_for_timeout(1800)
    expect(page.locator('#owner')).to_be_visible();expect(name).to_have_value('New home')
    page.evaluate("location.hash='#schedule'");page.wait_for_timeout(100)
    held();page.evaluate("location.hash='#mirror/edit'");wait_entered();name.fill('Unsaved local');name.press('Tab')
    page.wait_for_timeout(1800);expect(name).to_have_value('Unsaved local')
    remote_save('Other window');page.get_by_role('button',name='Save',exact=True).first.click()
    expect(page.locator('#status')).to_contain_text('changed in another window')
    expect(name).to_have_value('Unsaved local');assert not js,js
    page.screenshot(path=str(args.out/'face-conflict.png'),full_page=True);browser.close()
  finally:stop.set();worker.join(10)
  assert not errors,errors
 print('PASS stale face GET ordering, edited draft preservation and actual CAS conflict')
if __name__=='__main__':main()
