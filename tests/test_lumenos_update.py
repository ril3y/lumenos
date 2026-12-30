"""Host tests for services/lumenos-update (no device, no network, no systemd)."""
import gzip
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import contextlib
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / 'services/lumenos-update/lumenos-update'


def load(tmp):
    os.environ.update({
        'LUMENOS_UPDATE_STATE': str(tmp / 'state'),
        'LUMENOS_UPDATE_OPT': str(tmp / 'opt'),
        'LUMENOS_UPDATE_SIGNERS': str(tmp / 'allowed_signers'),
        'LUMENOS_UPDATE_CONF': str(tmp / 'update.conf'),
        'LUMENOS_UPDATE_MUTATION_LOCK': str(tmp / 'run/mutation.lock'),
    })
    loader = importlib.machinery.SourceFileLoader('lumenos_update_' + tmp.name, str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    from developer_updater_fixture import install_context
    install_context(module, tmp)
    return module


def make_release(version, files, platform_api=1, extra_members=(), channel_extra=None):
    raw = io.BytesIO()
    entries = []
    with tarfile.open(fileobj=raw, mode='w') as tar:
        for path, data in sorted(files.items()):
            info = tarfile.TarInfo(path)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
            entries.append({'path': path, 'bytes': len(data), 'mode': '0o644',
                            'sha256': hashlib.sha256(data).hexdigest()})
        for info, data in extra_members:
            tar.addfile(info, io.BytesIO(data) if data is not None else None)
    archive = gzip.compress(raw.getvalue(), mtime=0)
    name = f'lumenos-ui-{version}.tar.gz'
    manifest = json.dumps({'schema': 1, 'component': 'ui', 'version': version,
                           'platform_api': platform_api,
                           'archive': {'name': name, 'bytes': len(archive),
                                       'sha256': hashlib.sha256(archive).hexdigest()},
                           'files': entries}).encode()
    base = f'https://example.test/v{version}/'
    channel = json.dumps({'schema': 1, 'channel': 'stable', 'component': 'ui',
                          'version': version, 'platform_api': platform_api,
                          'manifest': {'url': base + 'm.json', 'bytes': len(manifest),
                                       'sha256': hashlib.sha256(manifest).hexdigest()},
                          'archive': {'url': base + name, 'bytes': len(archive),
                                      'sha256': hashlib.sha256(archive).hexdigest()},
                          **(channel_extra or {})}).encode()
    return channel, {base + 'm.json': manifest, base + name: archive}


@unittest.skipIf(shutil.which('ssh-keygen') is None, 'ssh-keygen missing')
class UpdaterTests(unittest.TestCase):
    CHANNEL = 'https://example.test/ui-stable.json'

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.key = self.tmp / 'key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key)], check=True)
        (self.tmp / 'allowed_signers').write_text(
            'lumenos-release namespaces="lumenos-update,lumenos-os-update" ' + (self.tmp / 'key.pub').read_text())
        self.m = load(self.tmp)
        self.conf = {'UI_CHANNEL_URL': self.CHANNEL}
        self.platform = {'ui_api': [1]}
        self.blobs = {}
        self.healthy = True
        self.calls = []
        # Never touch the host's systemd.
        self.m.systemctl = lambda *args: (self.calls.append(args),
                                          subprocess.CompletedProcess(args, 0, '', ''))[1]

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def sign(self, data, key=None, namespace='lumenos-update'):
        path = self.tmp / 'to-sign'
        path.write_bytes(data)
        sig = Path(str(path) + '.sig')
        if sig.exists():
            sig.unlink()
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-q', '-f', str(key or self.key),
                        '-n', namespace, str(path)], check=True)
        return sig.read_bytes()

    def publish(self, version, files=None, notes=None, **kw):
        files = files or {'www/index.html': f'<p>{version}</p>'.encode(), 'lib/feed.py': b'#'}
        if notes is not None:
            kw['channel_extra'] = {'notes': notes}
        channel, blobs = make_release(version, files, **kw)
        self.blobs.update(blobs)
        self.blobs[self.CHANNEL] = channel
        self.blobs[self.CHANNEL + '.sig'] = self.sign(channel)

    def fetch(self, url, limit):
        data = self.blobs[url]
        if len(data) > limit:
            raise self.m.UpdateError('too big')
        return data

    def probe(self, component, version):
        return (self.healthy, 'probe')

    def apply(self):
        return self.m.apply('ui', self.conf, self.platform, now=True, fetcher=self.fetch,
                            signers=self.tmp / 'allowed_signers', probe=self.probe)

    def current(self):
        return self.m.installed_version('ui')

    def test_install_upgrade_and_up_to_date(self):
        self.publish('1.0.0')
        self.assertEqual(self.apply(), 'installed')
        self.assertEqual(self.current(), '1.0.0')
        self.assertEqual((self.tmp / 'opt/ui/current/www/index.html').read_bytes(), b'<p>1.0.0</p>')
        self.assertEqual(self.apply(), 'up-to-date')
        self.publish('1.1.0')
        self.assertEqual(self.apply(), 'installed')
        self.assertEqual(self.current(), '1.1.0')
        self.assertTrue((self.tmp / 'opt/ui/1.0.0').is_dir(), 'previous kept for rollback')

    def test_release_is_readable_by_the_kiosk_under_private_worker_umask(self):
        self.publish('1.0.0', {'www/index.html':b'face','www/assets/icon.svg':b'icon','lib/nested/feed.py':b'#'})
        old=os.umask(0o077)
        try:self.assertEqual(self.apply(),'installed')
        finally:os.umask(old)
        release=self.tmp/'opt/ui/1.0.0'
        for folder in [self.tmp/'opt',self.tmp/'opt/ui',release,*[p for p in release.rglob('*')if p.is_dir()]]:
            self.assertEqual(folder.stat().st_mode&0o777,0o755,str(folder))
        for file in [p for p in release.rglob('*')if p.is_file()]:self.assertEqual(file.stat().st_mode&0o777,0o644,str(file))
        self.assertEqual(self.tmp.stat().st_mode&0o777,0o700,'private fixture ancestor stays private')

    def test_public_opt_parent_is_not_chmodded_through_a_readonly_unit_mount(self):
        self.publish('1.0.0')
        self.m.OPT.mkdir(mode=0o755)
        real_chmod=os.chmod
        def readonly_parent(path,mode,*args,**kwargs):
            if Path(path)==self.m.OPT:raise OSError(30,'read-only unit parent mount')
            return real_chmod(path,mode,*args,**kwargs)
        with mock.patch.object(self.m.os,'chmod',side_effect=readonly_parent):
            self.assertEqual(self.apply(),'installed')

    def test_failed_health_check_rolls_back_and_marks_bad(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        self.probe = lambda c, v: (v != '1.1.0', 'probe')   # only the candidate is unhealthy
        self.assertEqual(self.apply(), 'rolled-back')
        self.assertEqual(self.current(), '1.0.0')
        self.assertEqual(self.apply(), 'known-bad')
        self.assertEqual(self.current(), '1.0.0')

    def test_operator_rollback(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.2.0')
        self.apply()
        self.assertEqual(self.m.rollback('ui', probe=self.probe), '1.0.0')
        self.assertEqual(self.current(), '1.0.0')

    def test_release_without_required_entry_is_refused_before_activation(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0', files={'www/other.html': b'x', 'lib/feed.py': b'#'})
        with self.assertRaisesRegex(self.m.UpdateError, 'required files: www/index.html'):
            self.apply()
        self.assertEqual(self.current(), '1.0.0')
        self.assertNotIn('pending', self.m.load_state()['components']['ui'])
        self.assertFalse((self.tmp / 'opt/ui/1.1.0').exists())

    def test_boot_recovery_restores_an_interrupted_activation_offline_through_the_cli(self):
        """lumenos-update-recover.service at boot: `recover` restores the release the interrupted
        switch replaced, without fetching anything, whatever the automatic-install setting."""
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        def dies(component, version):
            raise KeyboardInterrupt   # stands in for a kill/power loss mid-activation
        self.probe = dies
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertEqual(self.current(), '1.1.0')
        def no_network(*a, **k):
            raise AssertionError('recovery must not fetch')
        checked = []
        with mock.patch.object(self.m, 'fetch', no_network), \
             mock.patch.object(self.m, 'restart_and_check', lambda c, v, **k: (checked.append(v), (True, 'ok'))[1]):
            self.assertEqual(self.m.main(['recover', '--component', 'ui']), 0)
            self.assertEqual(self.current(), '1.0.0')
            self.assertEqual(checked, ['1.0.0'], 'the restored release is health-checked')
            record = self.m.load_state()['components']['ui']
            self.assertNotIn('pending', record)
            self.assertIn('1.1.0', record['bad_versions'])
            self.assertEqual(self.m.main(['recover', '--component', 'ui']), 0, 'nothing pending: no change')
            self.assertEqual(checked, ['1.0.0'])
        self.publish('1.2.0')
        self.probe = dies
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        with mock.patch.object(self.m, 'restart_and_check', lambda c, v, **k: (False, 'web down')):
            self.assertEqual(self.m.main(['recover', '--component', 'ui']), 3, 'a failed restore is a failed unit')

    def test_exception_during_activation_restores_previous_and_marks_bad(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        def broken(component, version):
            if version == '1.1.0':
                raise FileNotFoundError('www/index.html')
            return True, 'ok'
        self.probe = broken
        self.assertEqual(self.apply(), 'rolled-back')
        self.assertEqual(self.current(), '1.0.0')
        self.assertEqual(self.apply(), 'known-bad', 'must not be reported up-to-date')
        self.assertIn('FileNotFoundError', self.m.load_state()['components']['ui']['last_error'])

    def test_interrupted_activation_is_undone_on_the_next_run(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        def dies(component, version):
            raise KeyboardInterrupt   # stands in for a kill/power loss mid-activation
        self.probe = dies
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertEqual(self.current(), '1.1.0')
        self.assertEqual(self.m.load_state()['components']['ui']['pending']['previous'], '1.0.0')
        self.probe = lambda c, v: (True, 'ok')
        self.assertEqual(self.apply(), 'known-bad')
        self.assertEqual(self.current(), '1.0.0')
        self.assertNotIn('pending', self.m.load_state()['components']['ui'])

    def test_rollback_actively_restarts_required_units(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        self.healthy = False
        self.calls.clear()
        self.probe = lambda c, v: (v == '1.0.0', 'probe')
        self.assertEqual(self.apply(), 'rolled-back')
        must = self.m.COMPONENTS['ui']['must_be_active']
        restarts = [c for c in self.calls if c[0] == 'restart' and c[1:] == must]
        self.assertEqual(len(restarts), 2, 'candidate and restored version are both started')
        self.assertEqual(restarts[-1][1:], ('lumenos-web.service', 'lumenos-kiosk.service'))
        self.assertNotIn('try-restart', [c[0] for c in restarts])

    def test_failed_rollback_is_reported_not_hidden(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        self.healthy = False
        self.assertEqual(self.apply(), 'rollback-failed')
        error = self.m.load_state()['components']['ui']['last_error']
        self.assertIn('restoring 1.0.0 also failed', error)
        self.assertEqual(self.current(), '1.0.0', 'still points at the last good version')

    def test_failed_restart_is_a_failed_health_check(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        self.m.systemctl = lambda *a: subprocess.CompletedProcess(a, 1 if a[0] == 'restart' else 0, '', 'boom')
        self.assertEqual(self.apply(), 'rollback-failed')

    def feeders(self, running, refuse=(), dead_after=(), times=1):
        """systemd as the health check sees it: which feeders ran before, which restarts fail and
        which units are down once the new release started."""
        state = {'restarted': 0}
        up = set(running) | set(self.m.COMPONENTS['ui']['must_be_active'])
        def systemctl(*a):
            self.calls.append(a)
            if a[0] == 'restart':
                state['restarted'] += 1
                fail = set(a[1:]) & set(refuse) and state['restarted'] <= times
                if fail:
                    up.difference_update(a[1:])      # a failed restart leaves the unit down
                else:
                    up.update(a[1:])                 # a unit restarted successfully runs
                return subprocess.CompletedProcess(a, 1 if fail else 0, '', 'unit failed')
            if a[0] == 'is-active':
                # Down only while the candidate runs (its first restarts), not after restoration.
                down = dead_after if 0 < state['restarted'] <= 2 else ()
                ok = a[-1] in up and a[-1] not in down
                return subprocess.CompletedProcess(a, 0 if ok else 3, '', '')
            return subprocess.CompletedProcess(a, 0, '', '')
        self.m.systemctl = systemctl

    def test_a_feeder_that_was_running_must_restart_and_stay_up_or_the_release_is_rolled_back(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        self.feeders(running={'lumenos-brief.service'}, refuse={'lumenos-brief.service'})
        self.assertEqual(self.apply(), 'rolled-back')
        self.assertIn('restart of lumenos-brief.service failed', self.m.load_state()['components']['ui']['last_error'])
        self.publish('1.2.0')
        self.feeders(running={'lumenos-brief.service'}, dead_after={'lumenos-brief.service'})
        self.assertEqual(self.apply(), 'rolled-back')
        self.assertIn('lumenos-brief.service did not come back', self.m.load_state()['components']['ui']['last_error'])

    def test_restoration_brings_back_the_feeders_that_ran_before_even_if_the_candidate_killed_them(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        # brief ran before; under the candidate it dies after its restart (and is still down when
        # restoration starts). Recomputing "running" then would leave it out.
        self.feeders(running={'lumenos-brief.service'}, dead_after={'lumenos-brief.service'})
        self.calls.clear()
        self.assertEqual(self.apply(), 'rolled-back')
        restarts = [a[1:] for a in self.calls if a[0] == 'restart']
        self.assertEqual(restarts.count(('lumenos-brief.service',)), 2, 'restarted for the candidate and again on restore')
        self.assertEqual(self.m.load_state()['components']['ui'].get('pending'), None)

    def test_the_expected_feeders_are_kept_with_the_pending_intent_for_recovery(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        self.feeders(running={'lumenos-brief.service', 'lumenos-conditions.service'})
        def dies(component, version):
            raise KeyboardInterrupt
        self.probe = dies
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        pending = self.m.load_state()['components']['ui']['pending']
        self.assertEqual(sorted(pending['feeders']), ['lumenos-brief.service', 'lumenos-conditions.service'])
        self.feeders(running=set())                     # after the crash nothing feeds yet
        self.calls.clear()
        self.probe = lambda c, v: (True, 'ok')
        self.assertEqual(self.m.recover_pending('ui', probe=self.probe), 'rolled-back')
        restarted = {u for a in self.calls if a[0] == 'restart' for u in a[1:]}
        self.assertLessEqual({'lumenos-brief.service', 'lumenos-conditions.service'}, restarted)
        self.assertIsNone(self.m.saved_feeders('ui', ['lumenos-kiosk.service']), 'only feeders, never must-run units')
        self.assertIsNone(self.m.saved_feeders('ui', 'lumenos-brief.service'))

    def test_a_present_but_invalid_feeder_record_refuses_recovery_and_keeps_the_intent(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        def dies(component, version):
            raise KeyboardInterrupt
        self.probe = dies
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.probe = lambda c, v: (True, 'ok')
        for bad in (None, 'lumenos-brief.service', ['lumenos-kiosk.service'], ['nope.service'],
                    ['lumenos-brief.service', 'lumenos-brief.service'], [1]):
            with self.subTest(bad=bad):
                state = self.m.load_state()
                state['components']['ui']['pending']['feeders'] = bad
                self.m.save_state(state)
                with self.assertRaisesRegex(self.m.UpdateError, 'invalid feeder record'):
                    self.m.recover_pending('ui', probe=self.probe)
                self.assertEqual(self.m.load_state()['components']['ui']['pending']['feeders'], bad)
                self.assertEqual(self.current(), '1.1.0', 'nothing was switched')
        state = self.m.load_state()
        del state['components']['ui']['pending']['feeders']          # an older intent: absent
        self.m.save_state(state)
        self.assertEqual(self.m.recover_pending('ui', probe=self.probe), 'rolled-back')
        self.assertEqual(self.current(), '1.0.0')

    def test_a_feeder_that_was_stopped_is_neither_started_nor_required(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0')
        self.calls.clear()
        self.feeders(running=set())
        self.assertEqual(self.apply(), 'installed')
        restarted = {u for a in self.calls if a[0] == 'restart' for u in a[1:]}
        self.assertEqual(restarted, set(self.m.COMPONENTS['ui']['must_be_active']))

    def test_state_is_fsynced_before_and_after_rename(self):
        events = []
        real_fsync, real_replace = os.fsync, os.replace
        def fsync(fd):
            events.append(('fsync', os.path.basename(os.readlink('/proc/self/fd/%d' % fd))))
            return real_fsync(fd)
        def replace(a, b):
            events.append(('replace', os.path.basename(b)))
            return real_replace(a, b)
        self.m.os.fsync, self.m.os.replace = fsync, replace
        try:
            self.m.save_state({'schema': 1, 'components': {}})
        finally:
            self.m.os.fsync, self.m.os.replace = real_fsync, real_replace
        self.assertEqual(events, [('fsync', 'state.json.tmp'), ('replace', 'state.json'), ('fsync', 'state')])

    def test_every_staged_directory_is_durable_before_the_release_is_published(self):
        self.publish('1.0.0', files={'www/index.html': b'<p>1</p>', 'www/img/deep/a.png': b'x', 'lib/feed.py': b'#'})
        events = []
        real_fsync, real_replace = os.fsync, os.replace
        def fsync(fd):
            target = os.readlink('/proc/self/fd/%d' % fd)
            if os.path.isdir(target):
                events.append(('fsync-dir', os.path.basename(target)))
            return real_fsync(fd)
        def replace(a, b):
            events.append(('replace', os.path.basename(a), os.path.basename(b)))
            return real_replace(a, b)
        self.m.os.fsync, self.m.os.replace = fsync, replace
        try:
            self.assertEqual(self.apply(), 'installed')
        finally:
            self.m.os.fsync, self.m.os.replace = real_fsync, real_replace
        publish = next(i for i, e in enumerate(events) if e[0] == 'replace' and e[2] == '1.0.0')
        before = {e[1] for e in events[:publish] if e[0] == 'fsync-dir'}
        self.assertLessEqual({'deep', 'img', 'www', 'lib'}, before)
        self.assertTrue(any(e[1].startswith('.staging-') for e in events[:publish] if e[0] == 'fsync-dir'))
        self.assertIn(('fsync-dir', 'ui'), events[publish:], 'the component directory after the rename')

    def test_a_prune_that_cannot_free_an_old_release_is_reported(self):
        if os.geteuid() == 0:
            self.skipTest('root removes the directory regardless of its mode')
        for v in ('1.0.0', '1.1.0', '1.2.0'):
            self.publish(v)
            self.apply()
        base = self.m.component_dir('ui')
        stuck = base / '0.9.0' / 'www'
        stuck.mkdir(parents=True)
        (stuck / 'index.html').write_text('x')
        stuck.chmod(0o500)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                self.m.prune('ui', {'1.2.0', '1.1.0'})
        finally:
            stuck.chmod(0o700)
        logged = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([(e['event'], e['path']) for e in logged], [('prune-incomplete', '0.9.0')])
        self.assertIn('Permission denied', logged[0]['error'])
        self.assertTrue((base / '1.2.0').is_dir() and (base / '1.1.0').is_dir(), 'kept releases untouched')

    def test_durable_write_completes_short_writes(self):
        real_write = os.write
        self.m.os.write = lambda fd, data: real_write(fd, bytes(data[:3]))   # at most 3 bytes per call
        try:
            self.m.durable_write(self.tmp / 'x.json', b'{"pending": "1.1.0"}\n')
        finally:
            self.m.os.write = real_write
        self.assertEqual((self.tmp / 'x.json').read_bytes(), b'{"pending": "1.1.0"}\n')

    def test_only_one_updater_runs_at_a_time(self):
        with self.m.exclusive(self.tmp / 'lock'):
            with self.assertRaisesRegex(self.m.UpdateBusy, 'another update is running'):
                with self.m.exclusive(self.tmp / 'lock'):
                    pass
        with self.m.exclusive(self.tmp / 'lock'):
            pass

    def test_the_shared_mutation_lock_comes_first_and_spans_updaters(self):
        # Another updater's own lock is different; the shared mutation lock still refuses.
        with self.m.exclusive(self.tmp / 'lock'):
            with self.assertRaises(self.m.UpdateBusy):
                with self.m.exclusive(self.tmp / 'other-lock'):
                    pass
        # Our own lock held without the shared one (an older updater): refused, shared one released.
        with self.m.exclusive(self.tmp / 'lock', mutation_lock=self.tmp / 'elsewhere.lock'):
            with self.assertRaisesRegex(self.m.UpdateBusy, 'another lumenos-update'):
                with self.m.exclusive(self.tmp / 'lock'):
                    pass
            with self.m.mutation():
                pass
        self.assertEqual((self.tmp / 'run').stat().st_mode & 0o777, 0o700)

    def test_a_busy_lock_exits_75_and_changes_nothing(self):
        with self.m.mutation():
            with mock.patch('sys.stdout', io.StringIO()):
                self.assertEqual(self.m.main(['check']), 75)
                self.assertEqual(self.m.main(['apply', '--now']), 75)
        self.assertFalse((self.tmp / 'state/status-ui.json').exists())

    def test_refuses_downgrade_and_replay(self):
        self.publish('2.0.0')
        self.apply()
        self.publish('1.9.9')
        self.assertEqual(self.apply(), 'up-to-date')
        self.assertEqual(self.current(), '2.0.0')

    def test_rejects_bad_or_foreign_signature(self):
        self.publish('1.0.0')
        other = self.tmp / 'other'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(other)], check=True)
        self.blobs[self.CHANNEL + '.sig'] = self.sign(self.blobs[self.CHANNEL], key=other)
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.apply()
        self.publish('1.0.0')
        self.blobs[self.CHANNEL] = self.blobs[self.CHANNEL].replace(b'1.0.0', b'9.0.0')
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.apply()
        self.assertIsNone(self.current())

    def test_an_os_channel_signature_is_not_a_ui_signature(self):
        # Same trusted key, allowed in both namespaces: an OS-namespace signature is refused here.
        self.publish('1.0.0')
        self.blobs[self.CHANNEL + '.sig'] = self.sign(self.blobs[self.CHANNEL], namespace='lumenos-os-update')
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.apply()
        self.assertIsNone(self.current())

    def test_rejects_tampered_archive_or_manifest(self):
        self.publish('1.0.0')
        url = [u for u in self.blobs if u.endswith('.tar.gz')][0]
        self.blobs[url] = self.blobs[url] + b'x'
        with self.assertRaisesRegex(self.m.UpdateError, 'archive hash'):
            self.apply()
        self.assertIsNone(self.current())
        ui = self.tmp / 'opt/ui'
        self.assertEqual(sorted(p.name for p in ui.iterdir()) if ui.exists() else [], [])

    def test_rejects_incompatible_platform(self):
        self.publish('1.0.0', platform_api=2)
        with self.assertRaisesRegex(self.m.UpdateError, 'platform_api'):
            self.apply()

    def test_rejects_unsafe_archive_members(self):
        for name in ('../evil', '/etc/passwd', 'www/../../x', 'other/file'):
            with self.subTest(name=name):
                with self.assertRaises(self.m.UpdateError):
                    self.m.safe_member_path(name, ('www/', 'lib/'))
        link = tarfile.TarInfo('www/link')
        link.type = tarfile.SYMTYPE
        link.linkname = '/etc/shadow'
        self.publish('1.0.0', extra_members=[(link, None)])
        with self.assertRaisesRegex(self.m.UpdateError, 'regular files'):
            self.apply()
        self.assertIsNone(self.current())

    def test_rejects_files_not_in_manifest(self):
        extra = tarfile.TarInfo('www/extra.js')
        extra.size = 1
        self.publish('1.0.0', extra_members=[(extra, b'x')])
        with self.assertRaisesRegex(self.m.UpdateError, 'not in manifest'):
            self.apply()

    def test_only_https(self):
        with self.assertRaisesRegex(self.m.UpdateError, 'https'):
            self.m.fetch('http://example.test/x', 10)

    def test_install_window(self):
        import time as t
        at = lambda h: t.struct_time((2026, 1, 1, h, 0, 0, 0, 1, -1))
        conf = {'INSTALL_HOURS': '02-05'}
        self.assertTrue(self.m.in_window(conf, at(3)))
        self.assertFalse(self.m.in_window(conf, at(12)))
        conf = {'INSTALL_HOURS': '23-04'}
        self.assertTrue(self.m.in_window(conf, at(1)))
        self.assertFalse(self.m.in_window(conf, at(10)))

    def test_check_persists_signed_availability_without_installing(self):
        self.publish('0.4.0')
        result=self.m.check('ui',self.conf,self.platform,self.fetch)
        self.assertEqual(result['available'],'0.4.0')
        state=self.m.load_state()['components']['ui']
        self.assertGreater(state['last_check'],0);self.assertEqual(state['available'],'0.4.0')
        self.assertIsNone(self.m.installed_version('ui'));self.assertEqual(self.calls,[])
    def test_automatic_installs_default_off_and_components_are_independent(self):
        self.publish('1.0.0')
        for flags in ({}, {'UI_AUTO_INSTALL': '0'}, {'OS_AUTO_INSTALL': '1'}):
            conf = {**self.conf, **flags}
            self.assertEqual(self.m.apply('ui', conf, self.platform, False, self.fetch, probe=self.probe), 'deferred')
            self.assertIsNone(self.current())
            self.assertEqual(self.m.load_state()['components']['ui']['available'], '1.0.0')
        with self.assertRaises(self.m.UpdateError):
            self.m.apply('ui', {**self.conf, 'UI_AUTO_INSTALL':'yes'}, self.platform, False, self.fetch, probe=self.probe)
        self.assertEqual(self.m.apply('ui', {**self.conf, 'UI_AUTO_INSTALL':'1'}, self.platform, False,
                                     self.fetch, probe=self.probe), 'installed')
        with self.assertRaises(SystemExit): self.m.main(['scheduled', '--now'])

    def test_stable_trust_cannot_admit_development_without_owner_configuration(self):
        for version in ('0.4.0-dev.10', '0.4.0-dev.20261228.10'):
            self.publish(version)
            with self.assertRaises(self.m.UpdateError):
                self.m.apply('ui', self.conf, self.platform, True, self.fetch, probe=lambda *a:(True,'test'))
            self.assertIsNone(self.m.installed_version('ui'))
    def test_developer_apply_retains_scoped_signer_and_replay_floor(self):
        from developer_updater_fixture import install_context
        P, S, T, R = install_context(self.m, self.tmp)
        key = self.tmp / 'development-key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
        pub = ' '.join(Path(str(key)+'.pub').read_text().split()[:2])
        pem = self.tmp / 'ca.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ed25519', '-nodes', '-days', '1',
                        '-subj', '/CN=Updater synthetic CA', '-addext', 'basicConstraints=critical,CA:TRUE',
                        '-keyout', str(self.tmp/'ca.key'), '-out', str(pem)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        endpoint = {'url': 'https://dev.example/dev/ui-dev.json', 'key': pub,
                    'ca': {'pem': pem.read_text(), 'sha256': hashlib.sha256(
                        P.ssl.PEM_cert_to_DER_cert(pem.read_text())).hexdigest()}}
        (self.tmp/'etc').mkdir(mode=0o700)
        (self.tmp/'var').mkdir(mode=0o700)
        (self.tmp/'var/lib').mkdir(mode=0o700)
        base = os.open(self.tmp, os.O_PATH | os.O_DIRECTORY)
        try: store = S.Store(P, base=base, owner=os.geteuid())
        finally: os.close(base)
        self.addCleanup(store.close)
        store.save({'enabled': True, 'components': {'ui': endpoint, 'os': None}}, 0)
        channel, payloads = make_release('0.4.0-dev.20261228.1', {'www/index.html': b'developer'},
            channel_extra={'channel': 'dev', 'development': {'schema': 1, 'revision': 7}})
        channel = channel.replace(b'https://example.test/', b'https://dev.example/dev/')
        self.blobs.update({url.replace('https://example.test/', 'https://dev.example/dev/'): data
                           for url, data in payloads.items()})
        self.blobs[endpoint['url']] = channel
        self.blobs[endpoint['url']+'.sig'] = self.sign(channel, key, 'lumenos-update-dev')
        outer = self
        class Private:
            def __init__(self, policy, selected, check, **kwargs):
                self.origin = ('dev.example', 443); self.check = check
            def fetch(self, url, limit, progress=None):
                outer.assertTrue(url.startswith('https://dev.example/dev/'))
                self.check(); data = outer.fetch(url, limit)
                if progress: progress(len(data))
                self.check(); return data
        # The real signature verifier runs; only the network is synthetic here.
        self.conf['UI_AUTO_INSTALL'] = '1'  # Dev mode stays manual even with automatic consent.
        with mock.patch.object(T, 'HttpsTransport', Private):
            self.assertEqual(self.m.apply('ui', self.conf, self.platform, False, self.fetch, probe=self.probe), 'deferred')
            self.assertIsNone(self.current())
            self.assertEqual(self.apply(), 'installed')
            origin = self.m.load_state()['components']['ui']['installed_release']['origin']
            self.assertEqual(origin['role'], 'developer')
            self.assertEqual(origin['signer'], P.public_key(pub).fingerprint)
            self.assertEqual(origin['revision'], 7)
            self.assertEqual(origin['raw_sha256'], hashlib.sha256(channel).hexdigest())
            self.assertEqual(R.Floors(P, store).get(origin['source_id']).revision, 7)
            changed = channel.replace(b'"revision": 7', b'"revision": 6')
            self.blobs[endpoint['url']] = changed
            self.blobs[endpoint['url']+'.sig'] = self.sign(changed, key, 'lumenos-update-dev')
            with self.assertRaisesRegex(self.m.UpdateError, 'backwards'):
                self.m.check('ui', self.conf, self.platform, self.fetch)
        snapshot = store.load()
        store.save({'enabled': False, 'components': {'ui': endpoint, 'os': None}}, snapshot.policy.revision)
        self.assertEqual(self.m.load_state()['components']['ui']['installed_release']['origin'], origin,
                         'turning developer mode off does not hide the installed developer origin')

    def test_numeric_prerelease_order_prevents_development_downgrade(self):
        v=self.m.parse_version
        self.assertLess(v('0.4.0-dev.2'),v('0.4.0-dev.10'))
        self.assertLess(v('0.4.0-dev.10'),v('0.4.0'))
    def test_kernel_component_preserves_the_build_number_in_legacy_component_text(self):
        release='6.18.60-lumenos-cma256-ab1'
        self.assertEqual(self.m.kernel_component(release,'Linux version '+release+' (builder) #4 SMP PREEMPT'),release+'+build.4')
        self.assertEqual(self.m.kernel_component(release,'#2 SMP #3 SMP'),release)
        self.assertIsNone(self.m.kernel_component('bad\nrelease','#4 SMP'))
        self.assertEqual(self.m.release_components({'kernel':release+'+build.4'}),{'kernel':release+'+build.4'})
    def test_version_order(self):
        v = self.m.parse_version
        self.assertLess(v('1.0.0-beta.1'), v('1.0.0'))
        self.assertLess(v('1.9.9'), v('1.10.0'))


    # -- signed release notes and the public status document ---------------------------
    NOTES = {'title': 'Calmer clock', 'items': ['Clock face uses less power', 'Weather card retries']}

    def record_status(self):
        """Every status document written, in order (copies)."""
        docs, real = [], self.m.StatusFile.write
        def write(status):
            docs.append(json.loads(json.dumps(status.doc)))
            return real(status)
        self.m.StatusFile.write = write
        self.addCleanup(setattr, self.m.StatusFile, 'write', real)
        return docs

    def phases(self, docs):
        out = []
        for doc in docs:
            if not out or out[-1] != doc['phase']:
                out.append(doc['phase'])
        return out

    def status_doc(self):
        return json.loads((self.tmp / 'state/status-ui.json').read_text())

    def test_notes_are_verified_kept_before_and_after_apply(self):
        self.publish('1.0.0')
        self.apply()
        self.publish('1.1.0', notes=self.NOTES)
        self.m.check('ui', self.conf, self.platform, self.fetch, signers=self.tmp / 'allowed_signers')
        record = self.m.load_state()['components']['ui']
        available = record['available_release']
        self.assertEqual({k: available[k] for k in ('version', 'notes')}, {'version': '1.1.0', 'notes': self.NOTES})
        self.assertEqual(available['origin']['role'], 'stable')
        self.assertEqual(available['origin']['raw_sha256'], hashlib.sha256(self.blobs[self.CHANNEL]).hexdigest())
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['current'], doc['available'], doc['notes']),
                         ('available', '1.0.0', '1.1.0', self.NOTES), 'shown before applying')
        self.assertEqual(doc['components'], [{'name': 'ui', 'from': '1.0.0', 'to': '1.1.0'}])
        self.assertEqual(self.apply(), 'installed')
        record = self.m.load_state()['components']['ui']
        self.assertEqual(record['installed_release'], available)
        old = record['previous_release']
        self.assertEqual({k: old[k] for k in ('version', 'notes')}, {'version': '1.0.0', 'notes': None})
        self.assertEqual(old['origin']['role'], 'stable')
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['current'], doc['installed_notes']), ('committed', '1.1.0', self.NOTES))
        self.assertEqual(self.m.rollback('ui', probe=self.probe), '1.0.0')
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['current'], doc['installed_notes']), ('rolled_back', '1.0.0', None))
        self.assertEqual(self.m.load_state()['components']['ui']['previous_release'], available)
        self.assertEqual(self.m.load_state()['components']['ui']['installed_release'], old)

    def test_old_channel_without_notes_still_installs(self):
        self.publish('1.0.0')
        self.assertNotIn(b'notes', self.blobs[self.CHANNEL])
        self.assertEqual(self.apply(), 'installed')
        self.assertIsNone(self.status_doc()['notes'])
        installed = self.m.load_state()['components']['ui']['installed_release']
        self.assertEqual({k: installed[k] for k in ('version', 'notes')}, {'version': '1.0.0', 'notes': None})
        self.assertEqual(installed['origin']['role'], 'stable')

    def test_notes_bounds_and_shape(self):
        ok = [{'title': 't' * 80, 'items': ['i' * 160] * 20}, {'title': 'Only a title'},
              {'title': 'Ünïcode — fine', 'items': []}]
        for notes in ok:
            with self.subTest(ok=notes):
                self.assertEqual(self.m.release_notes(notes)['title'], notes['title'])
        bad = [{'title': 't' * 81}, {'title': 'x', 'items': ['i' * 161]}, {'title': 'x', 'items': ['i'] * 21},
               {'title': ''}, {'title': ' padded'}, {'title': 'two\nlines'}, {'title': 'esc\x1b[2J'},
               {'title': 'bidi\u202eevil'}, {'title': 'x', 'items': ['tab\there']}, {'title': 'x', 'items': [3]},
               {'title': 5}, {'items': ['no title']}, {'title': 'x', 'html': '<b>'}, ['not', 'an', 'object'],
               {'title': 'x', 'items': 'not a list'}, {'title': 'x', 'items': ['\U0001F600' * 160] * 20}]
        for notes in bad:
            with self.subTest(bad=notes):
                with self.assertRaises(self.m.UpdateError):
                    self.m.release_notes(notes)
        self.assertIsNone(self.m.release_notes(None))

    def test_bad_notes_refuse_the_whole_channel(self):
        self.publish('1.0.0', notes={'title': 'x', 'extra': 1})
        with self.assertRaisesRegex(self.m.UpdateError, 'no other keys'):
            self.apply()
        self.assertIsNone(self.current())
        self.assertEqual(self.status_doc()['phase'], 'failed')

    def test_notes_are_covered_by_the_signature(self):
        self.publish('1.0.0', notes=self.NOTES)
        self.blobs[self.CHANNEL] = self.blobs[self.CHANNEL].replace(b'Calmer clock', b'Click here!!')
        with self.assertRaisesRegex(self.m.UpdateError, 'signature'):
            self.apply()
        self.assertIsNone(self.current())
        doc = self.status_doc()
        self.assertEqual((doc['phase'], doc['notes']), ('failed', None), 'unverified notes are never shown')

    def test_status_phases_of_an_apply(self):
        docs = self.record_status()
        self.publish('1.0.0', notes=self.NOTES)
        self.apply()
        self.assertEqual(self.phases(docs), ['checking', 'downloading', 'verifying', 'staged', 'trial', 'committed'])
        self.assertEqual(docs[-1]['result'], 'installed')
        docs.clear()
        self.apply()
        self.assertEqual(self.phases(docs), ['checking', 'up_to_date'])
        self.assertEqual(docs[-1]['components'], [])

    def test_status_phases_of_failures(self):
        self.publish('1.0.0')
        self.apply()
        docs = self.record_status()
        self.publish('1.1.0')
        url = [u for u in self.blobs if u.endswith('1.1.0.tar.gz')][0]
        self.blobs[url] += b'x'
        with self.assertRaises(self.m.UpdateError):
            self.apply()
        self.assertEqual(self.phases(docs), ['checking', 'downloading', 'verifying', 'failed'])
        self.assertEqual(docs[-1]['last_error'], 'archive hash does not match the signed channel')
        self.assertIsNone(docs[-1]['bytes_done'], 'transfer fields clear outside a transfer')
        docs.clear()
        self.publish('1.1.0')
        self.probe = lambda c, v: (v != '1.1.0', 'probe')
        self.assertEqual(self.apply(), 'rolled-back')
        self.assertEqual(self.phases(docs), ['checking', 'downloading', 'verifying', 'staged', 'trial', 'rolled_back'])
        self.assertEqual((docs[-1]['current'], docs[-1]['known_bad']), ('1.0.0', True))
        self.assertIn('activation of 1.1.0 failed', docs[-1]['last_error'])
        docs.clear()
        self.assertEqual(self.apply(), 'known-bad')
        self.assertEqual((docs[-1]['phase'], docs[-1]['result'], docs[-1]['known_bad']), ('available', 'known-bad', True))
        self.publish('1.2.0')
        self.healthy = False
        self.probe = lambda c, v: (False, 'probe')
        docs.clear()
        self.assertEqual(self.apply(), 'rollback-failed')
        self.assertEqual((docs[-1]['phase'], docs[-1]['result']), ('failed', 'rollback-failed'))

    def test_download_progress_bytes(self):
        self.publish('1.0.0')
        archive_url = [u for u in self.blobs if u.endswith('.tar.gz')][0]
        size = len(self.blobs[archive_url])
        docs = self.record_status()
        def fetch(url, limit, progress=None):
            data = self.blobs[url]
            if progress is not None:
                for end in range(1, len(data) + 1, max(1, len(data) // 4)):
                    progress(end)
                progress(len(data))
            return data
        ticks = iter(range(0, 1000, 2))
        with mock.patch.object(self.m.time, 'monotonic', lambda: next(ticks)):
            self.m.apply('ui', self.conf, self.platform, now=True, fetcher=fetch,
                         signers=self.tmp / 'allowed_signers', probe=self.probe)
        moving = [(d['bytes_done'], d['bytes_total'], d['file']) for d in docs if d['phase'] == 'downloading']
        self.assertGreaterEqual(len(moving), 4)
        self.assertEqual(moving[0], (0, size, 'lumenos-ui-1.0.0.tar.gz'))
        self.assertEqual(moving[-1][:2], (size, size))
        self.assertEqual([m[0] for m in moving], sorted(m[0] for m in moving), 'monotonic progress')

    def test_status_file_is_public_and_status_json_prints_it(self):
        self.publish('1.0.0', notes=self.NOTES)
        self.apply()
        path = self.tmp / 'state/status-ui.json'
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(set(self.status_doc()), set(self.m.STATUS_FIELDS))
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            self.assertEqual(self.m.main(['status', '--json']), 0)
        self.assertEqual(json.loads(out.getvalue()), self.status_doc())
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            self.m.main(['status'])
        self.assertEqual(set(json.loads(out.getvalue())), {'installed', 'state'}, 'plain status is unchanged')
        path.unlink()
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            self.m.main(['status', '--json'])
        doc = json.loads(out.getvalue())
        self.assertEqual((doc['phase'], doc['current'], doc['schema']), ('idle', '1.0.0', 1))

    def test_public_error_has_no_paths_or_url_secrets(self):
        e = self.m.public_error
        self.assertEqual(e(FileNotFoundError(2, 'No such file', '/var/lib/lumenos-update/x/state.json')),
                         "FileNotFoundError: [Errno 2] No such file: 'state.json'")
        self.assertEqual(e(self.m.UpdateError('download exceeds size limit: https://u:p@h.test/a.json?token=1')),
                         'download exceeds size limit: https://h.test/a.json')
        self.assertEqual(e(self.m.UpdateError('line\nbreak')), 'line break')
        self.assertLessEqual(len(e(self.m.UpdateError('x' * 999))), 200)

if __name__ == '__main__':
    unittest.main()
