"""Allowed networks walkthrough with synthetic auth and the real owner routes and a simulated configuration writer."""
import asyncio
import json
import hashlib
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from aiohttp import web
from playwright.sync_api import sync_playwright,expect
from owner_nav import tab
from owner_fit import fits
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'services/lumenos-control/server'))
import runtime as R
class FakeAuth:
    async def check(self,password=None):return 'synthetic' if password in (None,'synthetic-password') else None

with tempfile.TemporaryDirectory()as folder:
    base=Path(folder);key=base/'key.pem';cert=base/'cert.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(cert,key)
    sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();origin='https://127.0.0.1:'+str(sock.getsockname()[1])
    ready=threading.Event();stop=threading.Event();failures=[]
    home, vpn = '127.0.0.0/8', '192.168.3.2'
    networks = [home, '192.168.1.0/24']
    calls = []
    def reader():
        return json.dumps(networks).encode(), R.CONFIG.networks(networks)
    async def send(edit):
        assert edit['peer'] == '127.0.0.1' and 'password' not in edit
        assert edit['revision'] == hashlib.sha256(reader()[0]).hexdigest()
        calls.append(edit)
        if edit['op'] == 'add':
            networks.append(vpn+'/32')
        else:
            networks.remove(vpn+'/32')
            raise OSError('lost acknowledgement')
    async def serve():
        control=R.Control(base,auth=FakeAuth())
        runner=web.AppRunner(R.create_app(control,origin=origin,networks=networks,network_reader=reader,network_send=send,network_bind='192.168.1.8'),access_log=None)
        await runner.setup();await web.SockSite(runner,sock,ssl_context=ctx).start();ready.set()
        try:
            while not stop.is_set():await asyncio.sleep(.05)
        finally:await runner.cleanup();control.close()
    def thread():
        try:asyncio.run(serve())
        except BaseException as error:failures.append(error);ready.set()
    worker=threading.Thread(target=thread);worker.start();ready.wait(5)
    try:
        assert ready.is_set() and not failures, failures
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path='/usr/bin/chromium', args=['--no-sandbox'])
            for width, height in [(1120, 860), (390, 844)]:
                page = browser.new_page(ignore_https_errors=True, viewport={'width': width, 'height': height})
                calls.clear()
                page.goto(origin)
                password = 'synthetic-password'
                page.get_by_label('Mirror password',exact=True).fill(password)
                page.get_by_role('button',name='Sign in',exact=True).click()
                expect(page.locator('#view-home')).to_be_visible()
                tab(page,'System','Allowed networks')
                view = page.locator('#view-networks')
                expect(view).to_contain_text(home)
                expect(view).to_contain_text('Mirror’s own network')
                expect(view.get_by_role('button',name='Remove 192.168.1.0/24')).to_have_count(0)
                expect(view.get_by_role('button',name='Remove '+home)).to_have_count(0)
                if width > 760:
                    fits(page,'networks')
                view.get_by_label('IP address or CIDR').fill(vpn)
                add = view.get_by_role('button',name='Add address')
                add.click()
                dialog = page.locator('dialog.pw-confirm')
                expect(dialog).to_contain_text(vpn)
                dialog.get_by_role('button',name='Cancel').click()
                assert calls == []
                add.click()
                def confirm(verb, value):
                    dialog.get_by_label('Mirror password',exact=True).fill(value)
                    dialog.get_by_role('button',name=verb,exact=True).click()
                confirm('Allow access','wrong')
                expect(dialog).to_contain_text('Password not confirmed')
                confirm('Allow access',password)
                view.get_by_role('button',name='Remove '+vpn+'/32').click()
                confirm('Remove access',password)
                expect(page.locator('#status')).to_contain_text('could not confirm')
                expect(view).not_to_contain_text(vpn+'/32')
                assert [(c['op'], c['network']) for c in calls] == [('add', vpn), ('remove', vpn+'/32')]
                page.close()
            browser.close()
    finally:
        stop.set()
        worker.join(5)
    assert not failures, failures
