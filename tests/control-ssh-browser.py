"""Synthetic HTTPS walkthrough of SSH access. The real key store runs in a temporary home folder;
no sshd, PAM, systemd or real ~/.ssh is touched. Saves screenshots to --out."""
import argparse
import asyncio
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading

from aiohttp import web
from playwright.sync_api import expect, sync_playwright
from owner_fit import fits, shoot

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402

KEYGEN = shutil.which('ssh-keygen')
PASSWORD = 'synthetic-password'


def policy():
    """The routes module's own policy copy, so its SshError class is the one the routes catch."""
    return sys.modules['lumenos_ssh_routes'].P


class Auth:
    async def check(self, password=None):
        return 'synthetic' if password in (None, PASSWORD) else None


class Backend:
    """Stands in for the helper socket: the real Store, in a temporary home."""

    def __init__(self, home, etc):
        self.home, self.etc, self.calls = home, etc, []

    async def request(self, value):
        self.calls.append(dict(value))
        P = policy()
        store = P.Store(self.home, etc_ssh=self.etc, keygen=KEYGEN)
        if value['op'] == 'status':
            return store.status()
        if value['op'] == 'add':
            return store.add(value['key'])
        return store.remove(value['fingerprint'], confirm_last=value['confirm_last'])


def make_key(folder, name, *args):
    path = os.path.join(folder, name)
    subprocess.run([KEYGEN, '-q', '-N', '', '-C', name, '-f', path, *args], check=True)
    return Path(path + '.pub').read_text().strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        home, etc = base / 'mirror', base / 'etc-ssh'
        home.mkdir(mode=0o755)
        etc.mkdir()
        laptop = make_key(folder, 'laptop', '-t', 'ed25519')
        desktop = make_key(folder, 'desktop', '-t', 'ed25519')
        weak = make_key(folder, 'old-rsa', '-t', 'rsa', '-b', '2048')
        host = make_key(folder, 'host', '-t', 'ed25519')
        (etc / 'ssh_host_ed25519_key.pub').write_text(host + '\n')
        (home / '.ssh').mkdir(mode=0o700)
        (home / '.ssh/authorized_keys').write_text(laptop + '\n')
        os.chmod(home / '.ssh/authorized_keys', 0o600)

        key, cert = base / 'key', base / 'cert'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert),
                        '-days', '1', '-subj', '/CN=localhost'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        origin = 'https://127.0.0.1:' + str(sock.getsockname()[1])
        ready, stop, errors = threading.Event(), threading.Event(), []
        backend = Backend(home, etc)
        clock = [1000.]

        async def serve():
            control = R.Control(base / 'state', auth=Auth(), clock=lambda: clock[0])
            runner = web.AppRunner(R.create_app(control, origin=origin, networks=['127.0.0.0/8'], ssh_client=backend), access_log=None)
            await runner.setup()
            await web.SockSite(runner, sock, ssl_context=ctx).start()
            ready.set()
            try:
                while not stop.is_set():
                    await asyncio.sleep(.05)
            finally:
                await runner.cleanup()
                control.close()

        def thread():
            try:
                asyncio.run(serve())
            except BaseException as error:
                errors.append(error)
                ready.set()

        (base / 'state').mkdir(mode=0o700)
        os.chmod(base / 'state', 0o700)  # private regardless of the caller's umask
        worker = threading.Thread(target=thread)
        worker.start()
        assert ready.wait(5)
        keys_file = home / '.ssh/authorized_keys'
        try:
            assert not errors, errors
            host_fp = policy().parse_key(host)['fingerprint']
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox'])
                for width, height, scale in [(1120, 860, 1), (540, 960, 2), (390, 844, 2)]:
                    clock[0] += 600  # a fresh owner-password budget per viewport
                    keys_file.write_text(laptop + '\n')
                    page = browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=scale, ignore_https_errors=True)
                    js = []
                    page.on('pageerror', lambda error: js.append(str(error)))
                    page.goto(origin + '/#ssh')
                    page.get_by_label('Mirror password', exact=True).fill(PASSWORD)
                    page.get_by_role('button', name='Sign in', exact=True).click()
                    view = page.locator('#view-ssh')
                    keys = view.get_by_role('list', name='Keys that can log in')
                    expect(keys.locator('li')).to_have_count(1)
                    expect(keys).to_contain_text('laptop')
                    expect(view.locator('.host-keys')).to_contain_text(host_fp)
                    assert view.locator('input[type=password]').count() == 0
                    dialog = page.locator('dialog.pw-confirm')

                    # A weak key: the password is asked first, then the Mirror refuses it with its reason
                    # and nothing is written.
                    view.get_by_label('Public key').fill(weak)
                    view.get_by_role('button', name='Add key', exact=True).click()
                    dialog.get_by_label('Mirror password', exact=True).fill(PASSWORD)
                    dialog.get_by_role('button', name='Add key', exact=True).click()
                    expect(dialog).to_be_hidden()
                    expect(page.locator('#status')).to_contain_text('too small')
                    expect(keys.locator('li')).to_have_count(1)
                    assert keys_file.read_text() == laptop + '\n'

                    # Cancel sends nothing; a wrong password reopens the dialog; the right one adds the key.
                    view.get_by_label('Public key').fill(desktop)
                    view.get_by_role('button', name='Add key', exact=True).click()
                    expect(dialog).to_be_visible()
                    expect(dialog).to_contain_text('desktop')
                    dialog.get_by_role('button', name='Cancel', exact=True).click()
                    expect(dialog).to_be_hidden()
                    expect(keys.locator('li')).to_have_count(1)
                    view.get_by_role('button', name='Add key', exact=True).click()
                    dialog.get_by_label('Mirror password', exact=True).fill('wrong')
                    dialog.get_by_role('button', name='Add key', exact=True).click()
                    expect(dialog).to_contain_text('Password not confirmed')
                    dialog.get_by_label('Mirror password', exact=True).fill(PASSWORD)
                    dialog.get_by_role('button', name='Add key', exact=True).click()
                    expect(dialog).to_be_hidden()
                    expect(keys.locator('li')).to_have_count(2)
                    expect(view.get_by_label('Public key')).to_have_value('')
                    assert keys_file.read_text() == laptop + '\n' + desktop + '\n'
                    page.screenshot(path=str(args.out / ('ssh-%s-dpr%s.png' % (width, scale))), full_page=True)
                    if width == 1120:  # one screen on laptops; tiles at 1440, 1120 and 390
                        fits(page, 'ssh')
                        shoot(page, args.out, 'ssh')

                    # A failed add whose recovery read is held: nothing can be changed until the Mirror
                    # confirms the list. When the read then fails, the list stays stale and only
                    # Refresh is offered; Refresh confirms it again.
                    held = []
                    page.route('**/owner/ssh/keys', lambda route: route.fulfill(status=503, json={'error': 'ssh_unavailable'}))
                    page.route('**/owner/ssh', lambda route: held.append(route))
                    view.get_by_label('Public key').fill(weak.replace('old-rsa', 'again'))
                    view.get_by_role('button', name='Add key', exact=True).click()
                    dialog.get_by_label('Mirror password', exact=True).fill(PASSWORD)
                    dialog.get_by_role('button', name='Add key', exact=True).click()
                    expect(dialog).to_be_hidden()
                    page.wait_for_timeout(300)
                    assert held, 'no recovery read after a failed add'
                    expect(view.get_by_role('button', name='Remove laptop', exact=True)).to_be_disabled()
                    expect(view.get_by_role('button', name='Refresh', exact=True)).to_be_disabled()
                    held.pop().fulfill(status=503, json={'error': 'ssh_unavailable'})
                    expect(view).to_contain_text('This list is not confirmed')
                    expect(view.get_by_role('button', name='Remove laptop', exact=True)).to_be_disabled()
                    expect(view.get_by_role('button', name='Add key', exact=True)).to_be_disabled()
                    refresh = view.get_by_role('button', name='Refresh', exact=True)
                    expect(refresh).to_be_enabled()
                    page.unroute('**/owner/ssh/keys')
                    page.unroute('**/owner/ssh')
                    refresh.click()
                    expect(view).not_to_contain_text('This list is not confirmed')
                    expect(view.get_by_role('button', name='Remove laptop', exact=True)).to_be_enabled()
                    view.get_by_label('Public key').fill('')

                    # Removing one of two is a plain confirm; the last one warns about losing SSH.
                    view.get_by_role('button', name='Remove laptop', exact=True).click()
                    expect(dialog).to_contain_text('will no longer be able to log in')
                    dialog.get_by_label('Mirror password', exact=True).fill(PASSWORD)
                    dialog.get_by_role('button', name='Remove key', exact=True).click()
                    expect(dialog).to_be_hidden()
                    expect(keys.locator('li')).to_have_count(1)
                    view.get_by_role('button', name='Remove desktop', exact=True).click()
                    expect(dialog).to_contain_text('This is the last key')
                    dialog.get_by_label('Mirror password', exact=True).fill(PASSWORD)
                    dialog.get_by_role('button', name='Remove key', exact=True).click()
                    expect(dialog).to_be_hidden()
                    expect(view).to_contain_text('No key can log in')
                    assert keys_file.read_text() == ''
                    removes = [c for c in backend.calls if c['op'] == 'remove']
                    assert [c['confirm_last'] for c in removes[-2:]] == [False, True], removes

                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), width
                    page.screenshot(path=str(args.out / ('ssh-empty-%s-dpr%s.png' % (width, scale))), full_page=True)
                    assert not js, js
                    page.close()
                browser.close()
        finally:
            stop.set()
            worker.join(10)
        assert not errors, errors
    print('SSH access HTTPS walkthrough PASS (1120/540/390px, DPR 1/2)')


if __name__ == '__main__':
    main()
