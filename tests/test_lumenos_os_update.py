"""services/lumenos-ab/lumenos-os-update: signed staging, counted trial, commit or fallback."""
import hashlib
import importlib.machinery
import importlib.util
import io
from unittest import mock
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'services/lumenos-ab/lumenos-os-update'
CHANNEL = 'https://example.test/image-stable.json'
BASE = 'https://example.test/files/'
SIZE = 8 << 20                                   # control-block device stand-in
COPIES = (SIZE - (1 << 20), SIZE - (1 << 19))


def load(tmp):
    env = {
        'LUMENOS_UPDATE_LIB': str(ROOT / 'services/lumenos-update/lumenos-update'),
        'LUMENOS_ABCTL_LIB': str(ROOT / 'services/lumenos-ab/lumenos-abctl'),
        'LUMENOS_USERDATA': str(tmp / 'userdata'),
        'LUMENOS_LAYOUT_FILE': str(tmp / 'layout'),
        'LUMENOS_AB_DEVICE': str(tmp / 'control'),
        'LUMENOS_CMDLINE': str(tmp / 'cmdline'),
        'LUMENOS_UPDATE_SIGNERS': str(tmp / 'allowed_signers'),
        'LUMENOS_UPDATE_CONF': str(tmp / 'update.conf'),
        'LUMENOS_UPDATE_STATE': str(tmp / 'ui-state'),
        'LUMENOS_OS_UPDATE_DEFAULTS': str(tmp / 'defaults.conf'),
        'LUMENOS_OS_LAYOUT_RECEIPT': str(tmp / 'run/layout.json'),
        'LUMENOS_BOOT_ID_FILE': str(tmp / 'boot_id'),
        'LUMENOS_UPDATE_MUTATION_LOCK': str(tmp / 'run-lock/mutation.lock'),
    }
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        loader = importlib.machinery.SourceFileLoader('os_update_' + tmp.name, str(SCRIPT))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        from developer_updater_fixture import install_context
        install_context(module.U, tmp)
        return module
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k)
            else:
                os.environ[k] = v


@unittest.skipIf(shutil.which('ssh-keygen') is None, 'ssh-keygen missing')
class OsUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.key = self.tmp / 'key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key)], check=True)
        (self.tmp / 'allowed_signers').write_text(
            'lumenos-release namespaces="lumenos-update,lumenos-os-update" ' + (self.tmp / 'key.pub').read_text())
        (self.tmp / 'layout').write_text('ab-1\n')
        (self.tmp / 'boot_id').write_text('11111111-2222-3333-4444-555555555555\n')
        (self.tmp / 'defaults.conf').write_text('OS_CHANNEL_URL=%s\n' % CHANNEL)
        (self.tmp / 'userdata/slots/a').mkdir(parents=True)
        for path in ('userdata','userdata/slots','userdata/slots/a'):(self.tmp/path).chmod(0o755)
        self.m = load(self.tmp)
        self.A = self.m.A
        self.set_control(self.A.pack(b'a', b'\0', 0, 1))
        self.boot_into('a')
        self.blobs, self.calls, self.down = {}, [], set()
        self.factory(None)     # as installed: a valid slot.json in slot a (unversioned unless a test says)

    def tearDown(self):
        getattr(self, 'unlock', lambda: None)()
        shutil.rmtree(self.tmp)

    # -- fakes ---------------------------------------------------------------
    def boot_into(self, slot):
        (self.tmp / 'cmdline').write_text('console=ttymxc1 lumenos.slot=%s\n' % slot)

    def set_control(self, copy0, copy1=bytes(512)):
        data = bytearray(SIZE)
        for off, copy in zip(COPIES, (copy0, copy1)):
            data[off:off + 512] = copy
        (self.tmp / 'control').write_bytes(bytes(data))

    def copies(self):
        data = (self.tmp / 'control').read_bytes()
        return b''.join(data[off:off + 512] for off in COPIES)

    def fetch(self, url, limit):
        data = self.blobs[url]
        if len(data) > limit:
            raise self.m.UpdateError('too big')
        return data

    def opener(self, url):
        return io.BytesIO(self.blobs[url])

    def systemctl(self, *args):
        self.calls.append(args)
        code = 3 if args[:1] == ('is-active',) and args[-1] in self.down else 0
        if args == ('reboot',) and getattr(self, 'refuse_reboot', False):
            if self.refuse_reboot == 'timeout':
                raise subprocess.TimeoutExpired(['systemctl', 'reboot'], 60)
            if self.refuse_reboot == 'oserror':
                raise OSError(2, 'No such file or directory')
            return subprocess.CompletedProcess(args, 1, '', 'Failed to reboot: Access denied\n')
        return subprocess.CompletedProcess(args, code, '', '')

    def sign(self, data, key=None, namespace='lumenos-os-update'):
        path = self.tmp / 'to-sign'
        path.write_bytes(data)
        Path(str(path) + '.sig').unlink(missing_ok=True)
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-q', '-f', str(key or self.key), '-n', namespace,
                        str(path)], check=True)
        return Path(str(path) + '.sig').read_bytes()

    def publish(self, version, layout='ab-1', corrupt=None, grow=None, slot_version=None, **extra):
        tag = 'lumenos-' + version
        files = {name: ('%s %s\n' % (name, version)).encode() * 100 for name in self.m.SLOT_FILES}
        slot = {'schema': 1, 'layout': layout, 'tag': tag,
                'files': {n: {'sha256': hashlib.sha256(d).hexdigest(), 'bytes': len(d)} for n, d in files.items()},
                **({'version': slot_version} if slot_version else {})}
        slot_bytes = json.dumps(slot).encode()
        channel = json.dumps({'schema': 1, 'channel': 'stable', 'component': 'os', 'version': version, 'layout': layout, 'tag': tag,
                              'base_url': BASE,
                              'slot': {'url': BASE + 'slot.json', 'sha256': hashlib.sha256(slot_bytes).hexdigest()},
                              **extra}).encode()
        self.blobs.update({CHANNEL: channel, CHANNEL + '.sig': self.sign(channel), BASE + 'slot.json': slot_bytes})
        for name, data in files.items():
            if name == corrupt:
                data = data[:-1] + bytes([data[-1] ^ 1])      # same size, one bit off
            self.blobs[BASE + name] = data + b'X' if name == grow else data
        return files

    def control(self):
        _, block = self.A.choose(self.copies())
        return self.A.describe(block)

    def conf(self):
        return self.m.read_conf()

    def apply(self, **kw):
        return self.m.apply(self.conf(), now=True, fetcher=self.fetch, opener=self.opener,
                            signers=self.tmp / 'allowed_signers', systemctl=self.systemctl, **kw)

    def boot_ok(self):
        return self.m.boot_ok(self.conf(), systemctl=self.systemctl, wait=0, sleep=lambda s: None,
                              policy_verify=lambda: getattr(self, 'policy_valid', True))

    def uboot(self):
        """What boot.scr does on power-up (same model the U-Boot sandbox tests check)."""
        path = self.tmp / 'control'
        data = bytearray(path.read_bytes())
        slot, writes, _ = self.A.plan_boot(self.copies())
        for index, sector in writes:
            data[COPIES[index]:COPIES[index] + 512] = sector
        path.write_bytes(bytes(data))
        self.boot_into(slot.decode())
        return slot.decode()

    # -- tests ---------------------------------------------------------------
    def test_scheduled_os_default_off_with_independent_opt_in_and_manual_install(self):
        self.publish('1.1.0')
        for flags in ({}, {'OS_AUTO_INSTALL':'0'}, {'UI_AUTO_INSTALL':'1'}):
            self.assertEqual(self.m.apply({**self.conf(), **flags}, False, reboot=False,
                fetcher=self.fetch, opener=self.opener, signers=self.tmp/'allowed_signers',
                systemctl=self.systemctl), 'deferred')
            self.assertIsNone(self.control()['trial'])
        self.assertEqual(self.m.apply({**self.conf(), 'OS_AUTO_INSTALL':'1'}, False, reboot=False,
            fetcher=self.fetch, opener=self.opener, signers=self.tmp/'allowed_signers',
            systemctl=self.systemctl), 'staged')
        with self.assertRaises(SystemExit): self.m.main(['scheduled', '--now'])

    def test_developer_os_stream_uses_private_source_and_records_exact_origin(self):
        from developer_updater_fixture import configure_developer
        P, S, T, R, store, key, endpoint = configure_developer(
            self.m.U, self.tmp, 'os', 'https://dev.example/dev/image-dev.json')
        self.addCleanup(store.close)
        version = '1.1.0-dev.20261228.1'
        files = self.publish(version, channel='dev', development={'schema': 1, 'revision': 9})
        body = self.blobs[CHANNEL].replace(b'https://example.test/', b'https://dev.example/dev/')
        self.blobs.update({url.replace('https://example.test/', 'https://dev.example/dev/'): data
                           for url, data in list(self.blobs.items()) if url.startswith(BASE)})
        self.blobs[endpoint['url']] = body
        source = self.tmp / 'dev-channel-to-sign'; source.write_bytes(body)
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-q', '-f', str(key), '-n', 'lumenos-os-update-dev',
                        str(source)], check=True)
        self.blobs[endpoint['url']+'.sig'] = Path(str(source)+'.sig').read_bytes()
        streams = []; outer = self
        class Private:
            def __init__(self, policy, selected, check, **kwargs):
                self.origin = ('dev.example', 443); self.check = check
            def fetch(self, url, limit, progress=None):
                outer.assertTrue(url.startswith('https://dev.example/dev/'))
                self.check(); value = outer.fetch(url, limit); self.check()
                return value
            def chunks(self, url, limit):
                streams.append(url)
                value = self.fetch(url, limit)
                for offset in range(0, len(value), 97): yield value[offset:offset+97]
        def forbidden_stable_opener(url):
            raise AssertionError('developer payload escaped to stable/public transport')
        with mock.patch.object(T, 'HttpsTransport', Private):
            self.assertEqual(self.m.apply({**self.conf(), 'OS_AUTO_INSTALL':'1'}, False, fetcher=self.fetch,
                opener=forbidden_stable_opener, signers=self.tmp/'allowed_signers', systemctl=self.systemctl), 'deferred')
            self.assertEqual(self.control()['trial'], None)
            self.assertEqual(self.m.apply(self.conf(), True, reboot=False, fetcher=self.fetch,
                opener=forbidden_stable_opener, signers=self.tmp/'allowed_signers', systemctl=self.systemctl), 'staged')
        self.assertEqual(len(streams), 4)
        target = self.tmp/'userdata/slots/b'
        for name, value in files.items(): self.assertEqual((target/name).read_bytes(), value)
        origin = json.loads((target/'origin.json').read_bytes())
        self.assertEqual(origin['role'], 'developer')
        self.assertEqual(origin['namespace'], 'lumenos-os-update-dev')
        self.assertEqual(origin['signer'], P.public_key(endpoint['key']).fingerprint)
        self.assertEqual(origin['raw_sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(R.Floors(P, store).get(origin['source_id']).revision, 9)
        self.assertEqual(self.uboot(),'b')
        self.assertEqual(self.boot_ok(),'committed')
        state=json.loads((self.tmp/'userdata/os-update/state.json').read_bytes())
        self.assertEqual(state['installed_release']['origin'],origin)
        store.save({'enabled':False,'components':{'ui':None,'os':endpoint}},store.load().policy.revision)
        self.assertEqual(self.m.slot_release(b'b')['origin'],origin,
                         'OS commit and later Off retain the actual staged signer origin')

    def test_staged_public_payload_modes_are_independent_of_worker_umask(self):
        self.publish('1.1.0')
        old=os.umask(0o077)
        try:self.assertEqual(self.apply(reboot=False),'staged')
        finally:os.umask(old)
        import stat
        for name in (*self.m.SLOT_FILES,'slot.json','channel.json','channel.json.sig','origin.json'):
            self.assertEqual(stat.S_IMODE((self.tmp/'userdata/slots/b'/name).stat().st_mode),0o644)

    def test_stage_trial_commit(self):
        files = self.publish('1.1.0')
        self.assertEqual(self.apply(), 'staged')
        for name, data in files.items():
            self.assertEqual((self.tmp / 'userdata/slots/b' / name).read_bytes(), data)
        self.assertEqual(self.control(), {'active': 'a', 'trial': 'b', 'tries_left': 3, 'seq': 2})
        self.assertIn(('reboot',), self.calls)
        self.assertEqual(self.uboot(), 'b')
        self.assertEqual(self.boot_ok(), 'committed')
        self.assertEqual(self.control()['active'], 'b')
        self.assertIsNone(self.control()['trial'])
        state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
        self.assertEqual((state['version'], 'pending' in state), ('1.1.0', False))
        self.assertEqual(self.apply(), 'up-to-date', 'the committed slot carries its signed version')

    def test_a_commit_whose_record_fails_to_save_asks_for_a_retry_that_reconciles_it(self):
        self.publish('1.1.0')
        self.apply()
        self.assertEqual(self.uboot(), 'b')
        real, failed = self.m.save_state, []
        def flaky(state):
            if 'installed_at' in state and not failed:
                failed.append(True)
                raise OSError(28, 'No space left on device')
            return real(state)
        self.m.save_state = flaky
        self.addCleanup(setattr, self.m, 'save_state', real)
        with self.assertRaisesRegex(self.m.Reconcile, 'commit of slot b is not recorded yet'):
            self.boot_ok()
        self.assertEqual((self.control()['active'], self.control()['trial']), ('b', None),
                         'the control block was committed first')
        self.assertEqual(self.m.RETRY_EXIT, 4)
        unit = (ROOT / 'services/lumenos-ab/lumenos-boot-ok.service').read_text()
        self.assertIn('Restart=on-failure', unit)
        self.assertNotIn('4', [w for line in unit.splitlines() if line.startswith('RestartPreventExitStatus=')
                               for w in line.partition('=')[2].split()])
        self.assertEqual(self.boot_ok(), 'unchanged', 'the retry reconciles the recorded commit')
        state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
        self.assertEqual((state['version'], 'pending' in state), ('1.1.0', False))
        self.assertEqual(self.status_doc()['phase'], 'committed')

    # -- power cuts --------------------------------------------------------
    # A power cut is modelled by a forked child that dies with os._exit (no except/finally
    # handlers run, as on a real cut) just before its k-th durable operation: an fsync, a
    # pwrite to the control block, a rename or an rmtree. Dying before an fsync leaves the
    # preceding write visible, the superset of "landed, unsynced"; dying before the write's
    # own point covers "lost". The parent then plays boot.scr, boots what it picks and runs
    # the boot-time service, as the next power-up would.
    CUT = 77

    def cut_run(self, action, k):
        counter = self.tmp / 'cut-count'
        counter.unlink(missing_ok=True)
        pid = os.fork()
        if pid == 0:                                    # child: never returns
            code = 0
            try:
                calls = [0]
                # Fault indices must not depend on host I/O load crossing the
                # status writer's one-second presentation throttle. Freeze only
                # that injected display clock; updater/policy/verifier clocks stay real.
                status_init = self.m.U.StatusFile.__init__
                def fixed_status(status, *args, **kwargs):
                    kwargs['monotonic'] = lambda: 0
                    status_init(status, *args, **kwargs)
                self.m.U.StatusFile.__init__ = fixed_status

                def point(real):
                    def wrapped(*args, **kw):
                        calls[0] += 1
                        if calls[0] == k:
                            counter.write_text('cut:%d' % k)
                            os._exit(self.CUT)
                        return real(*args, **kw)
                    return wrapped
                os.fsync, os.pwrite, os.rename = point(os.fsync), point(os.pwrite), point(os.rename)
                shutil.rmtree = point(shutil.rmtree)
                try:
                    action()
                except BaseException:
                    code = 3
                counter.write_text(str(calls[0]))
            finally:
                os._exit(code)
        _, status = os.waitpid(pid, 0)
        return os.waitstatus_to_exitcode(status)

    def snapshot(self):
        snap = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, snap, True)
        for entry in self.tmp.iterdir():
            (shutil.copytree if entry.is_dir() else shutil.copy2)(entry, snap / entry.name)
        return snap

    def restore(self, snap):
        for entry in list(self.tmp.iterdir()):
            shutil.rmtree(entry) if entry.is_dir() and not entry.is_symlink() else entry.unlink()
        for entry in snap.iterdir():
            (shutil.copytree if entry.is_dir() else shutil.copy2)(entry, self.tmp / entry.name)

    def recover_to(self, version):
        """Power up repeatedly as a Mirror would (boot.scr, boot-ok, the next update run) and
        require it to end on `version`, committed, with nothing left half-done."""
        for _ in range(8):
            self.uboot()
            self.boot_ok()
            booted = self.A.booted_slot(str(self.tmp / 'cmdline'))
            if self.m.slot_version(booted) == version and self.control()['trial'] is None:
                break
            self.assertIn(self.apply(), ('staged', 'trial-pending'))
        booted = self.A.booted_slot(str(self.tmp / 'cmdline'))
        self.assertEqual(self.m.slot_version(booted), version)
        self.assertIsNone(self.control()['trial'])
        self.assertEqual(self.control()['active'], booted.decode())
        state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
        self.assertNotIn(version, state['bad_versions'])
        self.assertNotIn('pending', state)
        self.assertEqual([p.name for p in (self.tmp / 'userdata/slots').iterdir() if p.name.startswith('.')], [])
        for name, row in json.loads((self.tmp / 'userdata/slots' / booted.decode() / 'slot.json').read_text())['files'].items():
            data = (self.tmp / 'userdata/slots' / booted.decode() / name).read_bytes()
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (row['bytes'], row['sha256']))

    def cut_everywhere(self, prepare, action, version):
        prepare()
        snap = self.snapshot()
        self.assertEqual(self.cut_run(action, 10 ** 9), 0)
        points = int((self.tmp / 'cut-count').read_text())
        self.assertGreater(points, 5)
        for k in range(1, points + 1):
            with self.subTest(cut_before_point=k, of=points):
                self.restore(snap)
                self.m = load(self.tmp)                      # a fresh process after power-up
                self.A = self.m.A
                self.assertEqual(self.cut_run(action, k), self.CUT)
                self.assertEqual((self.tmp / 'cut-count').read_text(), 'cut:%d' % k)
                self.recover_to(version)
        return points

    def test_a_power_cut_at_any_point_of_staging_recovers(self):
        def prepare():
            self.factory('1.0.0')
            self.publish('1.1.0', slot_version='1.1.0')
        points = self.cut_everywhere(prepare, lambda: self.apply(reboot=False), '1.1.0')
        self.assertGreater(points, 10)

    def test_a_power_cut_at_any_point_of_the_trial_commit_recovers(self):
        def prepare():
            self.factory('1.0.0')
            self.publish('1.1.0', slot_version='1.1.0')
            self.assertEqual(self.apply(reboot=False), 'staged')
            self.assertEqual(self.uboot(), 'b')             # the trial boot, before boot-ok runs
        self.cut_everywhere(prepare, self.boot_ok, '1.1.0')

    def test_a_power_cut_while_recording_a_failed_trial_still_marks_it_bad_and_stays_on_the_old_slot(self):
        def prepare():
            self.factory('1.0.0')
            self.publish('1.1.0', slot_version='1.1.0')
            self.apply(reboot=False)
            self.down = {'lumenos-web.service'}
            for _ in range(3):                               # tries run out
                self.uboot(); self.boot_ok()
            self.assertEqual(self.uboot(), 'a')              # boot.scr fell back
            self.down = set()
        prepare()
        snap = self.snapshot()
        self.assertEqual(self.cut_run(self.boot_ok, 10 ** 9), 0)
        points = int((self.tmp / 'cut-count').read_text())
        for k in range(1, points + 1):
            with self.subTest(cut_before_point=k, of=points):
                self.restore(snap)
                self.m = load(self.tmp); self.A = self.m.A
                self.assertEqual(self.cut_run(self.boot_ok, k), self.CUT)
                self.assertEqual((self.tmp / 'cut-count').read_text(), 'cut:%d' % k)
                for _ in range(3):
                    self.uboot(); self.boot_ok()
                state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
                self.assertIn('1.1.0', state['bad_versions'])
                self.assertEqual(self.A.booted_slot(str(self.tmp / 'cmdline')), b'a')
                self.assertEqual((self.control()['active'], self.control()['trial']), ('a', None))
                self.assertEqual(self.apply(), 'known-bad')       # the bad release is not re-staged
                self.assertEqual(self.control()['trial'], None)

    def test_unhealthy_trial_reboots_until_tries_run_out_then_is_marked_bad(self):
        self.publish('1.1.0')
        self.apply()
        self.down = {'lumenos-web.service'}
        seen = []
        for _ in range(4):
            seen.append(self.uboot())
            seen.append(self.boot_ok())
        self.assertEqual(seen, ['b', 'unhealthy', 'b', 'unhealthy', 'b', 'unhealthy', 'a', 'trial-failed'])
        self.assertEqual(self.control(), {'active': 'a', 'trial': None, 'tries_left': 0, 'seq': 6})
        self.assertEqual(self.apply(), 'known-bad', 'a failed version is never retried')
        self.publish('1.2.0')
        self.down = set()
        self.assertEqual(self.apply(), 'staged', 'a newer version is still taken, into the same slot')

    def test_a_refused_restart_after_staging_is_reported_and_keeps_the_armed_trial(self):
        self.publish('1.1.0')
        self.refuse_reboot = True
        self.assertEqual(self.apply(), 'reboot-refused')
        self.assertIn(('reboot',), self.calls)
        self.assertEqual(self.control()['trial'], 'b', 'the trial stays armed for the next restart')
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['result']), ('staged', 'reboot-refused'))
        self.assertIn('restart was refused (Failed to reboot: Access denied)', doc['last_error'])
        self.assertIn('Restart the Mirror', doc['last_error'])
        self.refuse_reboot = False                     # the owner restarts: the trial runs as usual
        self.assertEqual(self.uboot(), 'b')
        self.assertEqual(self.boot_ok(), 'committed')

    def unconfirmed_restart(self, how):
        self.publish('1.1.0')
        self.refuse_reboot = how
        self.assertEqual(self.apply(), 'reboot-refused')
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['result']), ('staged', 'reboot-refused'))
        self.assertIn('Restart the Mirror', doc['last_error'])
        self.assertEqual(self.control()['trial'], 'b', 'the trial stays armed')
        self.refuse_reboot = False
        self.assertEqual(self.uboot(), 'b')
        self.assertEqual(self.boot_ok(), 'committed')
        return doc

    def test_a_restart_that_times_out_is_reported_as_unconfirmed_not_failed(self):
        self.assertIn('TimeoutExpired', self.unconfirmed_restart('timeout')['last_error'])

    def test_a_restart_that_cannot_be_asked_for_is_reported_as_unconfirmed_not_failed(self):
        self.assertIn('No such file or directory', self.unconfirmed_restart('oserror')['last_error'])

    def test_a_refused_restart_after_an_unhealthy_trial_is_reported(self):
        self.publish('1.1.0')
        self.apply()
        self.down = {'lumenos-web.service'}
        self.assertEqual(self.uboot(), 'b')
        self.refuse_reboot = True
        self.assertEqual(self.boot_ok(), 'unhealthy-reboot-refused')
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['result']), ('trial', 'reboot-refused'))
        self.assertIn('unhealthy (lumenos-web.service not active)', doc['last_error'])
        self.assertEqual(self.control()['trial'], 'b', 'boot.scr still counts the trial on the next restart')

    def test_a_dead_screen_path_is_unhealthy(self):
        for unit in ('lumenos-compositor.service', 'lumenos-kiosk.service'):
            self.setUp()
            self.publish('1.1.0')
            self.apply()
            self.uboot()
            self.down = {unit}
            self.assertEqual(self.boot_ok(), 'unhealthy', unit)
            self.assertEqual(self.control()['trial'], 'b', 'nothing committed')

    def fail_writes(self, count):
        """Power loss right AFTER each of the next `count` control-block writes lands."""
        real, left = self.A.Transaction.write, [count]
        def write(tx, *args):
            real(tx, *args)
            if left[0]:
                left[0] -= 1
                raise OSError('power cut')
        self.A.Transaction.write = write
        self.addCleanup(setattr, self.A.Transaction, 'write', real)

    def test_power_cut_while_clearing_a_failed_trial_keeps_it_known_bad(self):
        self.publish('1.1.0')
        self.apply()
        self.down = {'lumenos-web.service'}
        for _ in range(3):
            self.uboot(); self.boot_ok()
        self.assertEqual(self.uboot(), 'a')
        self.fail_writes(1)
        with self.assertRaises(OSError):
            self.boot_ok()                        # the clear landed; power went before anything after it
        self.assertIsNone(self.control()['trial'])
        self.assertEqual(self.boot_ok(), 'unchanged')
        self.assertEqual(self.apply(), 'known-bad', 'the failed version is never staged again')

    def test_power_cut_after_a_commit_is_reconciled(self):
        self.publish('1.1.0')
        self.apply()
        self.uboot()
        real = self.m.save_state
        def cut(state):
            raise OSError('power cut')
        self.m.save_state = cut
        with self.assertRaises(self.m.Reconcile):
            self.boot_ok()                        # block committed, state not saved: retry exit
        self.m.save_state = real
        self.assertEqual(self.control()['active'], 'b')
        self.assertEqual(self.boot_ok(), 'unchanged')
        state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
        self.assertEqual((state.get('version'), 'pending' in state), ('1.1.0', False))

    def test_a_corrupt_download_stages_nothing(self):
        self.publish('1.1.0', corrupt='root.img')
        with self.assertRaisesRegex(self.m.UpdateError, 'root.img does not match'):
            self.apply()
        self.assertEqual(sorted(p.name for p in (self.tmp / 'userdata/slots').iterdir()), ['a'])
        self.assertIsNone(self.control()['trial'])
        self.assertNotIn(('reboot',), self.calls)
        self.publish('1.1.0', grow='initrd')
        with self.assertRaisesRegex(self.m.UpdateError, 'payload stream exceeds its bound'):
            self.apply()
        self.assertEqual(sorted(p.name for p in (self.tmp / 'userdata/slots').iterdir()), ['a'])

    def test_bad_signature_and_wrong_layout_are_refused(self):
        self.publish('1.1.0')
        other = self.tmp / 'other'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(other)], check=True)
        self.blobs[CHANNEL + '.sig'] = self.sign(self.blobs[CHANNEL], other)
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.apply()
        self.publish('1.1.0', layout='single-1')
        with self.assertRaisesRegex(self.m.UpdateError, 'layout'):
            self.apply()
        self.assertIsNone(self.control()['trial'])

    def test_os_channel_has_its_own_signature_namespace(self):
        # The trusted key is allowed in both namespaces (as in the shipped allowed_signers), so
        # only the namespace separates a UI-signed file from an OS channel.
        self.assertEqual((self.m.NAMESPACE, self.m.U.NAMESPACE), ('lumenos-os-update', 'lumenos-update'))
        self.publish('1.1.0')
        body = self.blobs[CHANNEL]
        self.blobs[CHANNEL + '.sig'] = self.sign(body, namespace='lumenos-update')
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.apply()
        self.assertIsNone(self.control()['trial'])
        os_sig = self.sign(body)
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.m.U.verify_signature(body, os_sig, self.tmp / 'allowed_signers')     # the UI verifier
        self.m.U.verify_signature(body, self.sign(body, namespace='lumenos-update'), self.tmp / 'allowed_signers')
        self.blobs[CHANNEL + '.sig'] = os_sig
        self.assertEqual(self.apply(reboot=False), 'staged')

    def test_shipped_allowed_signers_admits_both_namespaces(self):
        line = (ROOT / 'services/lumenos-update/allowed_signers').read_text().split()
        self.assertEqual(line[:2], ['lumenos-release', 'namespaces="lumenos-update,lumenos-os-update"'])

    def test_slot_manifest_rows_must_be_exact(self):
        row = {'bytes': 10, 'sha256': 'a' * 64}
        good = {'schema': 1, 'layout': 'ab-1', 'tag': 't', 'files': {n: dict(row) for n in self.m.SLOT_FILES}}
        self.assertEqual(self.m.validate_slot_manifest(json.dumps(good).encode(), 't'), good)
        for case, value in SLOT_MANIFEST_REFUSALS(good, self.m):
            with self.subTest(case=case):
                with self.assertRaises(self.m.UpdateError):
                    self.m.validate_slot_manifest(value, 't')

    def test_anchored_fields_refuse_a_trailing_newline(self):
        U = self.m.U
        for call in (lambda: U.parse_version('1.1.0\n'), lambda: U.release_components({'kernel': '1.0\n'}),
                     lambda: self.m.parse_channel(json.dumps({
                         'schema': 1, 'component': 'os', 'version': '1.1.0', 'layout': 'ab-1', 'tag': 't',
                         'base_url': BASE, 'slot': {'url': BASE + 'slot.json', 'sha256': 'a' * 64 + '\n'}}).encode(),
                         'ab-1')):
            with self.assertRaises(U.UpdateError):
                call()

    def test_nothing_is_staged_while_a_trial_is_pending_or_off_the_active_slot(self):
        self.publish('1.1.0')
        self.apply()
        self.blobs.clear()
        self.assertEqual(self.apply(), 'trial-pending')
        self.set_control(self.A.pack(b'a', b'\0', 0, 9))
        self.boot_into('b')
        with self.assertRaisesRegex(self.m.UpdateError, 'not the active slot'):
            self.apply()

    def test_factory_boot_records_observed_components_without_an_ota_channel(self):
        self.factory('0.6.0')
        self.m.U.running_components=lambda version:{'kernel':'6.18.60-lumenos-cma256-ab1+build.1','rootfs':version}
        self.assertEqual(self.boot_ok(),'unchanged')
        path=self.tmp/'userdata/os-update/state.json';first=path.stat().st_ino
        record=json.loads(path.read_bytes())['installed_release']
        self.assertEqual(record['version'],'0.6.0')
        self.assertEqual(record['components'],{'kernel':'6.18.60-lumenos-cma256-ab1+build.1','rootfs':'0.6.0'})
        self.assertFalse((self.tmp/'userdata/slots/a/channel.json').exists())
        self.assertEqual(self.boot_ok(),'unchanged');self.assertEqual(path.stat().st_ino,first)
        self.publish('0.6.1',components={'kernel':'6.18.60-lumenos-cma256-ab1+build.2','rootfs':'0.6.1'})
        self.m.check(self.conf(),self.fetch,signers=self.tmp/'allowed_signers')
        changes=self.status_doc()['components']
        self.assertIn({'name':'kernel','from':'6.18.60-lumenos-cma256-ab1+build.1','to':'6.18.60-lumenos-cma256-ab1+build.2'},changes)
    def test_inactive_factory_slot_does_not_inherit_the_running_kernel(self):
        (self.tmp/'userdata/slots/b').mkdir(mode=0o755)
        self.factory('0.5.0',slot='b')
        with mock.patch.object(self.m.U,'running_components',side_effect=AssertionError('wrong slot')):
            self.assertEqual(self.m.slot_release(b'b')['components'],{'rootfs':'0.5.0'})

    def test_inventory_failure_does_not_prevent_boot_admission(self):
        self.factory('0.6.0')
        before=(self.tmp/'control').read_bytes()
        with mock.patch.object(self.m,'save_state',side_effect=OSError('no space left')):
            self.assertEqual(self.boot_ok(),'unchanged')
        self.assertEqual((self.tmp/'control').read_bytes(),before)
        receipt=json.loads((self.tmp/'run/layout.json').read_bytes())
        self.assertEqual((receipt['booted'],receipt['control']['active']),('a','a'))

    def test_boot_ok_on_a_plain_boot_changes_nothing(self):
        before = (self.tmp / 'control').read_bytes()
        self.assertEqual(self.boot_ok(), 'unchanged')
        self.assertEqual((self.tmp / 'control').read_bytes(), before)

    def test_old_inactive_slot_is_replaced_and_interrupted_staging_is_cleaned(self):
        (self.tmp / 'userdata/slots/b').mkdir()
        (self.tmp / 'userdata/slots/b/old-file').write_text('old')
        (self.tmp / 'userdata/slots/.staging-b').mkdir()
        (self.tmp / 'userdata/slots/.staging-b/partial').write_text('x')
        self.publish('1.1.0')
        self.apply(reboot=False)
        self.assertFalse((self.tmp / 'userdata/slots/b/old-file').exists())
        self.assertFalse((self.tmp / 'userdata/slots/.staging-b').exists())
        self.assertNotIn(('reboot',), self.calls)

    def unremovable(self, folder):
        """A /var layer the updater cannot fully remove, as a slot's earlier boot leaves one for a
        root without DAC override (directories owned by other users, mode 0700). Here: a directory
        this user may not write."""
        if os.geteuid() == 0:
            self.skipTest('root removes the directory regardless of its mode')
        locked = folder / 'var/upper/cache/lumenos-kiosk'
        locked.mkdir(parents=True)
        (locked / 'state').write_text('x')
        locked.chmod(0o500)
        self.unlock = lambda: locked.chmod(0o700)   # tearDown removes the tree before cleanups run
        return locked

    def test_a_previously_booted_inactive_slot_that_cannot_be_cleared_refuses_before_download(self):
        # 0.6.3 -> 0.7.0 on hardware: the old slot's /var layer survived a silent removal and the
        # final rename failed with "Directory not empty" after the whole download.
        self.unremovable(self.tmp / 'userdata/slots/b')
        self.publish('1.1.0')
        opened = []
        opener = self.opener
        self.opener = lambda url: opened.append(url) or opener(url)
        with self.assertRaisesRegex(self.m.UpdateError,
                                    r'could not clear the inactive slot b \(slots/b/var/upper/cache/lumenos-kiosk/state: Permission denied and \d+ more\); no slot file was downloaded'):
            self.apply(reboot=False)
        self.assertEqual(opened, [])
        self.assertFalse((self.tmp / 'userdata/slots/.staging-b').exists())
        self.assertIsNone(self.control()['trial'])
        self.assertNotIn(('reboot',), self.calls)
        self.assertEqual(self.status_doc()['phase'], 'failed')

    def test_an_interrupted_download_that_cannot_be_cleared_refuses_before_download(self):
        self.unremovable(self.tmp / 'userdata/slots/.staging-b')
        self.publish('1.1.0')
        with self.assertRaisesRegex(self.m.UpdateError, 'could not clear an interrupted download for slot b'):
            self.apply(reboot=False)
        self.assertFalse((self.tmp / 'userdata/slots/b').exists())
        self.assertIsNone(self.control()['trial'])

    def test_every_unit_that_runs_an_os_install_may_clear_a_previously_booted_slot(self):
        """Both ways an install runs (owner page, timer) must be able to delete files other users
        own, in 0700 and sticky directories, or clearing the inactive slot fails on hardware."""
        need = {'CAP_DAC_OVERRIDE', 'CAP_DAC_READ_SEARCH', 'CAP_FOWNER'}
        for unit in ('services/lumenos-control/server/lumenos-control-os-install.service',
                     'services/lumenos-ab/lumenos-os-update.service'):
            lines = [l.strip() for l in (ROOT / unit).read_text().splitlines()]
            caps = [l.partition('=')[2].split() for l in lines if l.startswith('CapabilityBoundingSet=')]
            with self.subTest(unit=unit):
                if caps:   # unrestricted when absent
                    self.assertLessEqual(need, set(caps[-1]), unit)
                self.assertFalse([l for l in lines if l.startswith(('User=', 'DynamicUser=yes')) and l != 'User=root'])

    def test_a_previously_booted_inactive_slot_is_cleared_completely(self):
        b = self.tmp / 'userdata/slots/b'
        for rel in ('var/upper/cache/lumenos-kiosk/state', 'var/upper/tmp/x', 'var/work/work/.keep', 'root.img'):
            (b / rel).parent.mkdir(parents=True, exist_ok=True)
            (b / rel).write_text('old')
        (b / 'var/upper/lib-link').symlink_to('/nonexistent')
        self.publish('1.1.0')
        self.assertEqual(self.apply(reboot=False), 'staged')
        self.assertEqual(sorted(p.name for p in b.iterdir()),
                         sorted(['channel.json', 'channel.json.sig', 'origin.json', 'slot.json', *self.m.SLOT_FILES]))


    # -- signed release notes, components and the public status document ---------------
    NOTES = {'title': 'Kernel 6.18.3', 'items': ['Wi-Fi reconnects after sleep', 'Camera starts faster']}
    PARTS = {'kernel': '6.18.3-lumenos-ab1', 'rootfs': '1.1.0', 'ui': '1.4.0'}

    def record_status(self):
        docs, real = [], self.m.U.StatusFile.write
        def write(status):
            docs.append(json.loads(json.dumps(status.doc)))
            return real(status)
        self.m.U.StatusFile.write = write
        self.addCleanup(setattr, self.m.U.StatusFile, 'write', real)
        return docs

    def phases(self, docs):
        out = []
        for doc in docs:
            if not out or out[-1] != doc['phase']:
                out.append(doc['phase'])
        return out

    def status_doc(self):
        return json.loads((self.tmp / 'userdata/os-update/status.json').read_text())

    def install_base(self, version='1.0.0', **extra):
        """Slot a already runs `version`, staged and committed by this updater."""
        self.publish(version, **extra)
        self.apply()
        self.uboot()
        self.assertEqual(self.boot_ok(), 'committed')
        self.set_control(self.A.pack(b'b', b'\0', 0, 1))   # keep later trials going into slot a
        self.boot_into('b')

    def factory(self, version=None, slot='a'):
        """What prepare-userdata leaves in /slots/<slot>: slot.json (recording `version`, if any)
        and no saved channel, as on a freshly installed Mirror."""
        files = {n: {'sha256': '0' * 64, 'bytes': 1} for n in self.m.SLOT_FILES}
        slot_json = {'schema': 1, 'layout': 'ab-1', 'tag': 'factory', 'files': files,
                     **({'version': version} if version is not None else {})}
        (self.tmp / 'userdata/slots' / slot / 'slot.json').write_text(json.dumps(slot_json))

    def test_first_update_after_install_refuses_an_older_release(self):
        """The factory slot has no saved channel: its slot.json version is what it runs."""
        self.factory('1.2.0')
        self.publish('1.1.0', slot_version='1.1.0')
        result = self.m.check(self.conf(), fetcher=self.fetch, signers=self.tmp / 'allowed_signers')
        self.assertEqual(result, {'installed': '1.2.0', 'available': '1.1.0'})
        self.assertEqual(self.status_doc()['phase'], 'up_to_date')
        before = self.copies()
        self.apply()
        self.assertEqual(self.status_doc()['phase'], 'up_to_date')
        self.assertEqual(self.copies(), before)                       # control block untouched
        self.assertFalse((self.tmp / 'userdata/slots/b').exists())   # nothing staged
        self.publish('1.2.0', slot_version='1.2.0')                   # the same release is not an update
        self.apply()
        self.assertEqual(self.copies(), before)
        self.publish('1.3.0', slot_version='1.3.0')
        self.assertEqual(self.apply(), 'staged')

    def test_damaged_installed_identity_refuses_check_and_apply(self):
        """Unreadable or malformed metadata is never the legacy "no version" case."""
        good = json.loads(json.dumps({'schema': 1, 'layout': 'ab-1', 'tag': 'factory', 'version': '9.0.0',
                                      'files': {n: {'sha256': '0' * 64, 'bytes': 1} for n in self.m.SLOT_FILES}}))
        slot_json = self.tmp / 'userdata/slots/a/slot.json'
        damage = {
            'invalid-version': lambda: slot_json.write_text(json.dumps({**good, 'version': 'nine'})),
            'broken-json': lambda: slot_json.write_text('{broken'),
            'missing': lambda: slot_json.unlink(missing_ok=True),
            'not-a-slot': lambda: slot_json.write_text(json.dumps({**good, 'layout': 'single'})),
            'corrupt-saved-channel': lambda: (slot_json.write_text(json.dumps(good)),
                                              (self.tmp / 'userdata/slots/a/channel.json').write_text('{x')),
            'saved-channel-bad-version': lambda: (slot_json.write_text(json.dumps(good)),
                                                  (self.tmp / 'userdata/slots/a/channel.json').write_text(
                                                      json.dumps({'version': 'latest'}))),
        }
        for name, change in damage.items():
            with self.subTest(name):
                (self.tmp / 'userdata/slots/a/channel.json').unlink(missing_ok=True)
                change()
                self.publish('1.0.0', slot_version='1.0.0')          # older than the real 9.0.0
                before = self.copies()
                for run in (lambda: self.m.check(self.conf(), fetcher=self.fetch,
                                                 signers=self.tmp / 'allowed_signers'), self.apply):
                    with self.assertRaisesRegex(self.m.UpdateError, 'damaged version metadata'):
                        run()
                    doc = self.status_doc()
                    self.assertEqual((doc['phase'], doc['result']), ('failed', 'error'))
                    self.assertIn('damaged version metadata', doc['last_error'])
                self.assertEqual(self.copies(), before)                    # control block untouched
                self.assertFalse((self.tmp / 'userdata/slots/b').exists())  # no inactive-slot writes
                state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
                self.assertIn('damaged version metadata', state['last_error'])

    def test_a_dev_install_accepts_any_release(self):
        self.factory('0.0.0-dev.0123456789ab')
        self.publish('0.1.0', slot_version='0.1.0')
        result = self.m.check(self.conf(), fetcher=self.fetch, signers=self.tmp / 'allowed_signers')
        self.assertEqual(result, {'installed': '0.0.0-dev.0123456789ab', 'available': '0.1.0'})
        self.assertEqual(self.status_doc()['phase'], 'available')

    def test_a_slot_with_no_recorded_version_still_updates(self):
        self.factory(None)                    # built before build-slot --version: nothing to compare
        self.publish('1.0.0')
        self.assertEqual(self.m.check(self.conf(), fetcher=self.fetch, signers=self.tmp / 'allowed_signers'),
                         {'installed': None, 'available': '1.0.0'})

    def test_the_saved_channel_wins_over_slot_json(self):
        self.factory('0.0.0-dev.1', slot='a')
        self.install_base('1.1.0')            # staged into b with its channel; now booted b
        self.assertEqual(self.m.slot_version(b'b'), '1.1.0')
        self.assertEqual(self.m.slot_version(b'a'), '0.0.0-dev.1')   # untouched factory slot
        self.publish('1.0.5', slot_version='1.0.5')                   # older than the OTA-installed 1.1.0
        before = self.copies()
        self.apply()
        self.assertEqual(self.copies(), before)

    def test_slot_json_naming_another_version_than_its_channel_is_refused(self):
        self.factory('1.0.0')
        self.publish('1.1.0', slot_version='1.0.9')
        with self.assertRaisesRegex(self.m.UpdateError, 'version disagrees'):
            self.apply()
        self.assertFalse((self.tmp / 'userdata/slots/b/slot.json').exists())
        bad = json.dumps({'schema': 1, 'layout': 'ab-1', 'tag': 't', 'version': 'latest',
                          'files': {n: {'sha256': '0' * 64, 'bytes': 1} for n in self.m.SLOT_FILES}}).encode()
        with self.assertRaises(self.m.UpdateError):
            self.m.validate_slot_manifest(bad)

    def test_notes_and_components_flow_from_check_to_commit(self):
        self.install_base('1.0.0', components={'kernel': '6.18.2-lumenos-ab1', 'rootfs': '1.0.0'})
        docs = self.record_status()
        self.publish('1.1.0', notes=self.NOTES, components=self.PARTS)
        result = self.m.check(self.conf(), fetcher=self.fetch, signers=self.tmp / 'allowed_signers')
        self.assertEqual(result, {'installed': '1.0.0', 'available': '1.1.0'})
        state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
        offered = state['available_release']
        self.assertEqual({k: offered[k] for k in ('version', 'notes', 'components')},
                         {'version': '1.1.0', 'notes': self.NOTES, 'components': self.PARTS})
        self.assertEqual(offered['origin']['role'], 'stable')
        self.assertEqual(offered['origin']['raw_sha256'], hashlib.sha256(self.blobs[CHANNEL]).hexdigest())
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['current'], doc['available'], doc['notes']),
                         ('available', '1.0.0', '1.1.0', self.NOTES))
        self.assertEqual(doc['components'], [{'name': 'kernel', 'from': '6.18.2-lumenos-ab1', 'to': '6.18.3-lumenos-ab1'},
                                             {'name': 'rootfs', 'from': '1.0.0', 'to': '1.1.0'},
                                             {'name': 'ui', 'from': None, 'to': '1.4.0'}])
        docs.clear()
        self.assertEqual(self.apply(), 'staged')
        self.assertEqual(self.phases(docs), ['checking', 'downloading', 'verifying', 'staged', 'rebooting'])
        self.assertEqual(self.uboot(), 'a')
        docs.clear()
        self.assertEqual(self.boot_ok(), 'committed')
        self.assertEqual(self.phases(docs), ['trial', 'committed'])
        doc = self.status_doc()
        self.assertEqual((doc['current'], doc['installed_notes'], doc['last_error']), ('1.1.0', self.NOTES, None))
        self.assertEqual(doc['components'][0], {'name': 'kernel', 'from': '6.18.2-lumenos-ab1', 'to': '6.18.3-lumenos-ab1'})
        state = json.loads((self.tmp / 'userdata/os-update/state.json').read_text())
        self.assertEqual(state['installed_release'], offered)
        self.assertEqual(state['installed_release']['origin']['role'], 'stable')

    def test_old_channel_without_notes_or_components_still_installs(self):
        self.publish('1.1.0')
        self.assertEqual(self.apply(), 'staged')
        doc = self.status_doc()
        self.assertEqual((doc['notes'], doc['components'], doc['phase']), (None, [], 'rebooting'))

    def test_bad_notes_or_components_refuse_the_channel(self):
        bad = [{'notes': {'title': 'x', 'body': '<script>'}}, {'notes': {'title': 'a' * 81}},
               {'notes': {'title': 'x', 'items': ['line\nbreak']}}, {'components': {'bootloader': '1'}},
               {'components': {'kernel': 'has space'}}, {'components': {'kernel': 6}}, {'components': {}},
               {'components': ['kernel']}]
        for extra in bad:
            with self.subTest(extra=extra):
                self.publish('1.1.0', **extra)
                with self.assertRaises(self.m.UpdateError):
                    self.apply()
                self.assertIsNone(self.control()['trial'])
                self.assertEqual(self.status_doc()['phase'], 'failed')

    def test_notes_and_components_are_covered_by_the_signature(self):
        for old, new in ((b'Camera starts faster', b'Visit evil.example'), (b'1.4.0', b'9.9.9')):
            with self.subTest(field=old):
                self.publish('1.1.0', notes=self.NOTES, components=self.PARTS)
                self.blobs[CHANNEL] = self.blobs[CHANNEL].replace(old, new)
                with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
                    self.apply()
                self.assertIsNone(self.status_doc()['notes'])

    def test_download_progress_spans_every_slot_file(self):
        files = self.publish('1.1.0')
        total = sum(len(d) for d in files.values())
        docs = self.record_status()
        ticks = iter(range(0, 10000, 2))
        with mock.patch.object(self.m.U.time, 'monotonic', lambda: next(ticks)):
            self.apply(reboot=False)
        moving = [(d['bytes_done'], d['bytes_total'], d['file']) for d in docs if d['phase'] == 'downloading']
        self.assertEqual(moving[0], (0, total, 'Image'))
        self.assertEqual(moving[-1][:2], (total, total))
        self.assertEqual([m[0] for m in moving], sorted(m[0] for m in moving))
        self.assertEqual({m[2] for m in moving[1:]}, set(self.m.SLOT_FILES), 'names the file in flight')
        self.assertEqual(docs[-1]['phase'], 'staged')
        self.assertIsNone(docs[-1]['bytes_done'])

    def test_failure_phases_and_short_last_error(self):
        docs = self.record_status()
        self.publish('1.1.0', corrupt='root.img')
        with self.assertRaises(self.m.UpdateError):
            self.apply()
        self.assertEqual(self.phases(docs), ['checking', 'downloading', 'failed'])
        self.assertEqual(docs[-1]['last_error'], 'root.img does not match slot.json (size or sha256)')
        self.assertNotIn(str(self.tmp), json.dumps(self.status_doc()))
        docs.clear()
        self.publish('1.1.0', notes=self.NOTES)
        self.apply()
        self.down = {'lumenos-web.service'}
        for _ in range(3):
            self.uboot()
            self.assertEqual(self.boot_ok(), 'unhealthy')
            doc = self.status_doc()
            self.assertEqual((doc['phase'], doc['result']), ('rebooting', 'unhealthy'))
            self.assertIn('lumenos-web.service', doc['last_error'])
        self.uboot()
        self.assertEqual(self.boot_ok(), 'trial-failed')
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['known_bad'], doc['current']), ('rolled_back', True, None))
        self.assertIn('1.1.0 failed its health check', doc['last_error'])
        self.assertEqual(self.apply(), 'known-bad')
        self.assertEqual((self.status_doc()['phase'], self.status_doc()['result']), ('available', 'known-bad'))

    def test_an_interrupted_step_is_reported_on_the_next_boot(self):
        self.publish('1.1.0')
        status = self.m.open_status()
        status.set(phase='downloading', bytes_done=5, bytes_total=10)    # then power was lost
        self.assertEqual(self.boot_ok(), 'unchanged')
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['result'], doc['bytes_done']), ('failed', 'interrupted', None))
        self.apply(reboot=False)
        self.assertEqual(self.status_doc()['phase'], 'staged')
        self.assertEqual(self.apply(), 'trial-pending')
        self.assertEqual((self.status_doc()['phase'], self.status_doc()['result']), ('staged', 'trial-pending'))

    def test_status_json_prints_the_document_and_is_public(self):
        self.publish('1.1.0', notes=self.NOTES, components=self.PARTS)
        self.apply(reboot=False)
        path = self.tmp / 'userdata/os-update/status.json'
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(set(self.status_doc()), set(self.m.U.STATUS_FIELDS + self.m.U.STATUS_EXTRA_FIELDS))
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            self.assertEqual(self.m.main(['status', '--json']), 0)
        self.assertEqual(json.loads(out.getvalue()), self.status_doc())
        path.unlink()
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            self.m.main(['status', '--json'])
        self.assertEqual(json.loads(out.getvalue())['phase'], 'idle')

    # -- layout receipt (owner page admission) ---------------------------------
    def receipt(self):
        path = self.tmp / 'run/layout.json'
        return json.loads(path.read_text()) if path.exists() else None

    def test_boot_ok_writes_a_boot_bound_layout_receipt_after_its_verdict(self):
        self.assertEqual(self.boot_ok(), 'unchanged')
        doc = self.receipt()
        self.assertEqual({k: doc[k] for k in ('schema', 'layout', 'boot_id', 'booted', 'control')},
                         {'schema': 1, 'layout': 'ab-1', 'boot_id': '11111111-2222-3333-4444-555555555555',
                          'booted': 'a', 'control': {'active': 'a', 'trial': None, 'tries_left': 0, 'seq': 1}})
        self.assertEqual((self.tmp / 'run/layout.json').stat().st_mode & 0o777, 0o644)

    def test_receipt_follows_commit_and_rollback_but_not_an_unhealthy_trial(self):
        self.publish('1.1.0')
        self.apply()
        self.uboot()
        self.down = {'lumenos-web.service'}
        self.assertEqual(self.boot_ok(), 'unhealthy')
        self.assertIsNone(self.receipt(), 'no receipt while a trial is undecided')
        self.down = set()
        self.assertEqual(self.boot_ok(), 'committed')
        self.assertEqual((self.receipt()['booted'], self.receipt()['control']['active']), ('b', 'b'))

    def test_no_receipt_without_the_ab_layout_or_a_valid_control_block(self):
        (self.tmp / 'layout').unlink()
        self.assertEqual(self.boot_ok(), 'unchanged')
        self.assertIsNone(self.receipt())
        (self.tmp / 'layout').write_text('ab-1\n')
        self.set_control(bytes(512))
        with self.assertRaisesRegex(self.m.UpdateError, 'no valid boot control block'):
            self.boot_ok()
        self.assertIsNone(self.receipt())

    def test_a_receipt_write_failure_never_fails_boot_ok(self):
        (self.tmp / 'run').write_text('not a directory')
        self.assertEqual(self.boot_ok(), 'unchanged')

    def test_policy_service_is_mandatory_even_with_empty_health_override(self):
        self.publish('1.1.0'); self.apply(); self.uboot()
        before = self.copies(); self.calls.clear(); self.down.add(self.m.POLICY_UNIT)
        outcome = self.m.boot_ok({**self.conf(), 'OS_HEALTH_UNITS': ''}, systemctl=self.systemctl,
                                 wait=0, sleep=lambda _: None, policy_verify=lambda: True)
        self.assertEqual(outcome, 'unhealthy')
        self.assertEqual(self.copies(), before, 'failed policy never commits a trial')
        self.assertIn(('reboot',), self.calls)
        self.assertIn('scheduled update safeguards did not start', self.status_doc()['last_error'])
        self.assertIsNone(self.receipt())

    def test_policy_fresh_verification_is_required_after_active_service(self):
        self.publish('1.1.0'); self.apply(); self.uboot()
        before = self.copies(); self.calls.clear(); self.policy_valid = False
        self.assertEqual(self.boot_ok(), 'unhealthy')
        self.assertEqual(self.copies(), before)
        self.assertIn(('is-active', '--quiet', self.m.POLICY_UNIT), self.calls)
        self.assertIn('scheduled update safeguards failed verification', self.status_doc()['last_error'])
        self.assertIn(('reboot',), self.calls)
        self.assertIsNone(self.receipt())

    def test_policy_verification_exception_is_an_unhealthy_verdict_not_a_skipped_trial(self):
        self.publish('1.1.0'); self.apply(); self.uboot()
        before = self.copies()
        for error in (OSError('injected'), subprocess.TimeoutExpired(['policy'], 30), RuntimeError('unexpected')):
            def verify(): raise error
            self.calls.clear()
            self.assertEqual(self.m.boot_ok(self.conf(), systemctl=self.systemctl, wait=0,
                                           sleep=lambda _: None, policy_verify=verify), 'unhealthy')
            self.assertEqual(self.copies(), before)
            self.assertIn(('reboot',), self.calls)
            self.assertIn('could not be verified', self.status_doc()['last_error'])

    def test_failed_policy_reboot_refusal_stays_truthful_and_armed(self):
        self.publish('1.1.0'); self.apply(); self.uboot()
        before = self.copies(); self.policy_valid = False; self.refuse_reboot = True
        self.assertEqual(self.boot_ok(), 'unhealthy-reboot-refused')
        self.assertEqual(self.copies(), before)
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['result']), ('trial', 'reboot-refused'))
        self.assertIn('scheduled update safeguards failed verification', doc['last_error'])
        self.assertIsNone(self.receipt())

    def test_committed_boot_policy_failure_reports_without_reboot_or_admission(self):
        self.assertEqual(self.boot_ok(), 'unchanged')
        self.assertIsNotNone(self.receipt())
        before = self.copies(); self.calls.clear(); self.policy_valid = False
        with self.assertRaisesRegex(self.m.UpdateError, 'scheduled update safeguards'):
            self.boot_ok()
        self.assertEqual(self.copies(), before)
        self.assertNotIn(('reboot',), self.calls)
        self.assertIsNone(self.receipt())
        self.assertEqual((self.status_doc()['phase'], self.status_doc()['result']), ('failed', 'unhealthy'))

    def test_repaired_committed_boot_policy_clears_only_its_health_refusal(self):
        self.policy_valid = False
        with self.assertRaises(self.m.PolicyUnhealthy): self.boot_ok()
        self.policy_valid = True; self.calls.clear()
        self.assertEqual(self.boot_ok(), 'unchanged')
        self.assertNotIn(('reboot',), self.calls)
        self.assertIsNotNone(self.receipt())
        self.assertEqual((self.status_doc()['phase'], self.status_doc()['result'], self.status_doc()['last_error']),
                         ('idle', None, None))

    def test_fallback_records_the_failed_trial_even_when_policy_is_broken_and_never_reboots(self):
        self.publish('1.1.0'); self.apply()
        self.set_control(self.A.pack(b'a', b'b', 0, 8)); self.boot_into('a')
        self.calls.clear(); self.policy_valid = False
        with self.assertRaisesRegex(self.m.UpdateError, 'scheduled update safeguards'):
            self.boot_ok()
        self.assertEqual((self.control()['active'], self.control()['trial']), ('a', None))
        self.assertIn('1.1.0', self.m.load_state()['bad_versions'])
        self.assertNotIn(('reboot',), self.calls)
        self.assertIsNone(self.receipt())
        fault=self.status_doc()['policy_fault']
        self.assertEqual((self.status_doc()['phase'],self.status_doc()['result']),('rolled_back','trial-failed'))
        self.assertIn('trial of 1.1.0 failed',self.status_doc()['last_error'])
        self.assertEqual((fault['boot_id'],fault['reason']),(self.m.U.boot_id(),'update_policy_failed'))
        self.policy_valid=True
        self.assertEqual(self.boot_ok(),'unchanged')
        self.assertIsNone(self.status_doc()['policy_fault'])
        self.assertEqual(self.status_doc()['phase'],'rolled_back')

    def test_policy_failure_stays_visible_and_bounded_with_many_health_failures(self):
        self.publish('1.1.0'); self.apply(); self.uboot()
        self.down.update(self.m.HEALTH_UNITS); self.policy_valid = False
        self.assertEqual(self.boot_ok(), 'unhealthy')
        self.assertLessEqual(len(self.status_doc()['last_error']), 200)
        self.assertIn('scheduled update safeguards failed verification', self.status_doc()['last_error'])
        self.refuse_reboot = True
        self.assertEqual(self.boot_ok(), 'unhealthy-reboot-refused')
        self.assertLessEqual(len(self.status_doc()['last_error']), 200)
        self.assertIn('scheduled update safeguards failed verification', self.status_doc()['last_error'])

    def test_healthy_policy_does_not_erase_an_ordinary_failed_update(self):
        self.m.open_status().set(phase='failed', result='error', last_error='download failed')
        self.assertEqual(self.boot_ok(), 'unchanged')
        self.assertEqual((self.status_doc()['phase'], self.status_doc()['result'], self.status_doc()['last_error']),
                         ('failed', 'error', 'download failed'))
        self.assertIsNotNone(self.receipt())

    def test_owner_policy_ensure_calls_new_helper_for_verify_and_install(self):
        from unittest.mock import patch
        replies = [subprocess.CompletedProcess([], 1, stderr=b'scheduled policy is not installed'),
                   subprocess.CompletedProcess([], 0, stderr=b'')]
        with patch.object(self.m.U.subprocess, 'run', side_effect=replies) as run:
            self.m.U.ensure_scheduled_policy()
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         [['/usr/bin/python3', '-I', '-B', '/usr/share/lumenos/update/update-policy', mode]
                          for mode in ('--verify', '--install')])

    def test_default_policy_verifier_uses_only_fixed_image_helper_and_verify(self):
        from unittest.mock import patch
        with patch.object(self.m.U.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(self.m.policy_health(self.systemctl, self.m.U.verify_scheduled_policy), (True, None))
        argv = run.call_args.args[0]
        self.assertEqual(argv, ['/usr/bin/python3', '-I', '-B', '/usr/share/lumenos/update/update-policy', '--verify'])
        self.assertTrue(run.call_args.kwargs['close_fds'])
        self.assertEqual(run.call_args.kwargs['env'], {'PATH': '/usr/bin:/usr/local/sbin', 'LC_ALL': 'C'})

    def test_policy_health_does_not_swallow_process_cancellation(self):
        for error in (KeyboardInterrupt(),SystemExit(4)):
            with self.assertRaises(type(error)):
                self.m.policy_health(self.systemctl,lambda: (_ for _ in ()).throw(error))


def SLOT_MANIFEST_REFUSALS(good, m):
    """(case, slot.json bytes) that both the device and scripts/make-os-channel.py refuse."""
    def with_row(name, row):
        doc = json.loads(json.dumps(good))
        doc['files'][name] = row
        return json.dumps(doc).encode()

    def with_key(key, value):
        doc = json.loads(json.dumps(good))
        doc[key] = value
        return json.dumps(doc).encode()
    sha = 'a' * 64
    return [
        ('zero bytes', with_row('root.img', {'bytes': 0, 'sha256': sha})),
        ('negative bytes', with_row('initrd', {'bytes': -1, 'sha256': sha})),
        ('bool bytes', with_row('Image', {'bytes': True, 'sha256': sha})),
        ('float bytes', with_row('Image', {'bytes': 10.0, 'sha256': sha})),
        ('string bytes', with_row('Image', {'bytes': '10', 'sha256': sha})),
        ('oversized', with_row('root.img', {'bytes': m.MAX_FILE + 1, 'sha256': sha})),
        ('short sha', with_row('initrd', {'bytes': 10, 'sha256': 'a' * 63})),
        ('newline sha', with_row('initrd', {'bytes': 10, 'sha256': sha + '\n'})),
        ('upper sha', with_row('initrd', {'bytes': 10, 'sha256': 'A' * 64})),
        ('row is a list', with_row('Image', [10, sha])),
        ('row is a string', with_row('Image', sha)),
        ('extra row key', with_row('Image', {'bytes': 10, 'sha256': sha, 'url': 'https://x/'})),
        ('missing bytes', with_row('Image', {'sha256': sha})),
        ('files is a list', with_key('files', list(m.SLOT_FILES))),
        ('extra file', with_row('extra', {'bytes': 10, 'sha256': sha})),
        ('wrong layout', with_key('layout', 'single-1')),
        ('wrong schema', with_key('schema', 2)),
        ('no tag', with_key('tag', None)),
        ('other tag', with_key('tag', 'u')),
        ('not an object', b'[]'),
        ('duplicate key', b'{"schema": 1, "schema": 1}'),
        ('too large', json.dumps({**good, 'pad': 'x' * m.MAX_SLOT_JSON}).encode()),
    ]


if __name__ == '__main__':
    unittest.main()
