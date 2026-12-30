"""Static contract: every unit that runs an update path may do what that path's code does.

On hardware (0.6.3 -> 0.7.0) the owner-page OS install failed because its sandbox could not
remove the inactive slot; review then found the same class of mismatch in the verifier and the
settings helper. Unit tests run as an unrestricted user and never see a unit's restrictions, so
this test reads the units themselves and checks them against the paths the code names in its own
constants. It does not replace running the real units (tests/qemu-owner-units.py).
"""
import hashlib
import importlib.machinery
import importlib.util
import os
import unittest
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / 'services/lumenos-control/server'


def load(name, rel, **env):
    """The module with its production path constants: no LUMENOS_* override except library paths."""
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / rel))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith('LUMENOS_')}
    os.environ.update(env)
    try:
        loader.exec_module(module)
    finally:
        for k in env:
            os.environ.pop(k, None)
        os.environ.update(saved)
    return module


U = load('contract_lumenos_update', 'services/lumenos-update/lumenos-update')
O = load('contract_lumenos_os_update', 'services/lumenos-ab/lumenos-os-update',
         LUMENOS_UPDATE_LIB=str(ROOT / 'services/lumenos-update/lumenos-update'),
         LUMENOS_ABCTL_LIB=str(ROOT / 'services/lumenos-ab/lumenos-abctl'))
R = load('contract_developer_runtime', 'services/lumenos-update/developer_runtime.py')


def unit(rel):
    """{key: [values...]} for the [Service]/[Socket] keys of a unit file; repeated keys accumulate."""
    out = {}
    for line in (ROOT / rel).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith(('#', ';', '[')) or '=' not in line:
            continue
        key, _, value = line.partition('=')
        out.setdefault(key, []).append(value)
    return out


def last(u, key, default=None):
    return u[key][-1] if key in u else default


def capabilities(u):
    """None for an unrestricted bounding set, else the set of capability names."""
    if 'CapabilityBoundingSet' not in u:
        return None
    return set(last(u, 'CapabilityBoundingSet').split())


def writable(u):
    """None when the file system is not made read-only, else the writable path prefixes."""
    if last(u, 'ProtectSystem') != 'strict':
        return None
    paths = set()
    for value in u.get('ReadWritePaths', []):
        paths |= {p.lstrip('-+') for p in value.split()}
    for value in u.get('RuntimeDirectory', []):
        paths |= {'/run/' + p for p in value.split()}
    for value in u.get('StateDirectory', []):
        paths |= {'/var/lib/' + p for p in value.split()}
    if last(u, 'PrivateTmp') == 'yes':
        paths |= {'/tmp', '/var/tmp'}
    return paths


def covered(path, prefixes):
    path = PurePosixPath(path)
    return any(path == PurePosixPath(p) or PurePosixPath(p) in path.parents for p in prefixes)


LOCK_DIR = U.MUTATION_LOCK.parent                     # shared update mutation lock
CONFIG_DIR = U.CONF.parent                            # update.conf, developer.json, their locks
FLOORS = Path('/', *R.FLOOR_PARTS) / R.FLOOR_NAME      # developer replay floors (developer_runtime)
UI_STATE = U.STATE_DIR
UI_PAYLOAD = U.OPT / 'ui'
DELTA_SCRATCH = O.delta_scratch()
OS_STATE = O.USERDATA / 'os-update'
OS_SLOTS = O.slots_dir()
JOB_STATE = Path('/var/lib/lumenos-control-updates')
VERIFY = {'CAP_SETUID', 'CAP_SETGID'}                 # developer_transport.Verifier drops to nobody
CLEAR_SLOT = {'CAP_DAC_OVERRIDE', 'CAP_DAC_READ_SEARCH', 'CAP_FOWNER'}

# Each unit that runs an update path: what its code writes and which capabilities it uses.
CONTRACT = {
    'services/lumenos-control/server/lumenos-control-ui-check.service':
        ({LOCK_DIR, UI_STATE, FLOORS, JOB_STATE}, VERIFY),
    'services/lumenos-control/server/lumenos-control-ui-install.service':
        ({LOCK_DIR, UI_STATE, UI_PAYLOAD, FLOORS, JOB_STATE}, VERIFY),
    'services/lumenos-control/server/lumenos-control-os-check.service':
        ({LOCK_DIR, OS_STATE, FLOORS, JOB_STATE}, VERIFY),
    'services/lumenos-control/server/lumenos-control-os-install.service':
        ({LOCK_DIR, OS_STATE, OS_SLOTS, DELTA_SCRATCH, FLOORS, JOB_STATE}, VERIFY | CLEAR_SLOT),
    'services/lumenos-control/server/lumenos-control-updates@.service':
        ({LOCK_DIR, CONFIG_DIR / 'update.conf', CONFIG_DIR / 'developer.json', UI_STATE, OS_STATE, JOB_STATE},
         set()),
    'services/lumenos-update/lumenos-update.service':
        ({LOCK_DIR, UI_STATE, UI_PAYLOAD, FLOORS}, VERIFY),
    'services/lumenos-update/lumenos-update-recover.service':
        ({LOCK_DIR, UI_STATE, UI_PAYLOAD}, set()),
    'services/lumenos-ab/lumenos-os-update.service':
        ({LOCK_DIR, OS_STATE, OS_SLOTS, DELTA_SCRATCH, FLOORS}, VERIFY | CLEAR_SLOT),
}


class UpdateUnitContract(unittest.TestCase):
    def test_every_update_unit_may_write_what_its_code_writes(self):
        for rel, (paths, _caps) in CONTRACT.items():
            u = unit(rel)
            allowed = writable(u)
            if allowed is None:
                continue
            for path in sorted(map(str, paths)):
                with self.subTest(unit=rel, path=path):
                    self.assertTrue(covered(path, allowed), '%s cannot write %s (writable: %s)'
                                    % (Path(rel).name, path, sorted(allowed)))

    def test_every_update_unit_keeps_the_capabilities_its_code_uses(self):
        for rel, (_paths, need) in CONTRACT.items():
            caps = capabilities(unit(rel))
            with self.subTest(unit=rel):
                if caps is not None:
                    self.assertLessEqual(need, caps, Path(rel).name)

    def test_a_unit_that_drops_to_nobody_does_not_name_a_user(self):
        # Found on the real image (QEMU, 0.7.1 test build): with User= set (even User=root),
        # systemd's seccomp filter, installed by SystemCallFilter=, LockPersonality=, PrivateDevices=,
        # ProtectKernel*= and similar, makes setreuid fail with EPERM. ssh-keygen then never runs
        # and every check fails with "signature verifier is unavailable". Root is the default.
        for rel, (_paths, need) in CONTRACT.items():
            if not VERIFY <= need:
                continue
            u = unit(rel)
            with self.subTest(unit=rel):
                self.assertNotIn('User', u, Path(rel).name + ' must not set User=')
                self.assertNotIn('Group', u, Path(rel).name + ' must not set Group=')

    def test_updaters_start_isolated_and_write_no_bytecode_but_may_read_the_images(self):
        # -I: no user/site paths, so every import path is on the read-only, verified image (/usr);
        # -B: nothing is written. The image's own stdlib bytecode may be read: ignoring it
        # (pycache_prefix=/dev/null) recompiled every import, ~2.1 s per call on the Mirror's A53
        # against the helper's 5 s status deadline (measured on 0.7.1, 2026-12-30).
        launchers = ['services/lumenos-control/server/updates_policy.py',
                     'services/lumenos-update/lumenos-update', 'services/lumenos-update/lumenos-update-policy.service']
        for rel in launchers:
            text = (ROOT / rel).read_text()
            with self.subTest(launcher=rel):
                self.assertNotIn('pycache_prefix', text)
                self.assertTrue("'-I','-B'" in text or "'-I', '-B'" in text or 'python3 -I -B ' in text, rel)

    def test_frozen_timer_body_is_explicit_legacy_exception_not_owner_launcher(self):
        frozen = ROOT / 'services/lumenos-update/update-dispatch'
        self.assertEqual(hashlib.sha256(frozen.read_bytes()).hexdigest(),
                         'c6971a22e644d8b4ceec0d2f4cd203b1734fc1364e27ed07128f95ed282aa775')
        self.assertIn('/update/update-policy', (ROOT/'services/lumenos-update/lumenos-update-policy.service').read_text())
        self.assertIn('/update/update-policy', (ROOT/'services/lumenos-update/lumenos-update').read_text())

    def test_boot_judgment_wants_policy_while_timers_still_require_it(self):
        boot = (ROOT/'services/lumenos-update/10-boot-update-policy.conf').read_text()
        timer = (ROOT/'services/lumenos-update/10-owner-update-policy.conf').read_text()
        self.assertIn('Wants=lumenos-update-policy.service', boot)
        self.assertIn('After=lumenos-update-policy.service', boot)
        self.assertNotIn('Requires=', boot)
        self.assertIn('Requires=lumenos-update-policy.service', timer)
        web = load('guard_web_stage', 'image/prepare-web-kiosk.py').source_map()
        self.assertEqual(web['usr/share/lumenos/update/update-policy'],
                         ('services/lumenos-update/update-policy', 0o644))
        self.assertEqual(web['usr/lib/systemd/system/lumenos-boot-ok.service.d/10-owner-update-policy.conf'][0],
                         'services/lumenos-update/10-boot-update-policy.conf')
        for name in ('lumenos-update', 'lumenos-os-update'):
            self.assertEqual(web['usr/lib/systemd/system/'+name+'.service.d/10-owner-update-policy.conf'][0],
                             'services/lumenos-update/10-owner-update-policy.conf')

    def test_the_shared_mutation_lock_directory_is_declared_alike_everywhere(self):
        # A unit that writes the lock must create /run/lumenos-update itself (any of them may run
        # first after boot) with the same mode, and keep it for the others.
        for rel, (paths, _caps) in CONTRACT.items():
            u = unit(rel)
            if writable(u) is None:
                continue
            with self.subTest(unit=rel):
                self.assertIn(LOCK_DIR.name, ' '.join(u.get('RuntimeDirectory', [])).split())
                self.assertEqual(last(u, 'RuntimeDirectoryMode'), '0700')
                self.assertEqual(last(u, 'RuntimeDirectoryPreserve'), 'yes')

    def test_delta_uses_existing_owner_memory_and_tasks_budget(self):
        owner = unit('services/lumenos-control/server/lumenos-control-os-install.service')
        self.assertEqual(last(owner, 'MemoryMax'), '512M')
        self.assertEqual(last(owner, 'TasksMax'), '32')
        self.assertEqual(O.D.MAX_IMAGE, O.MAX_FILE)
        self.assertEqual(O.D.BUFFER, 1 << 20)
        self.assertEqual(DELTA_SCRATCH.parent, OS_STATE)
        self.assertFalse(covered(DELTA_SCRATCH, {OS_SLOTS}))

    def test_units_that_open_the_control_block_see_real_devices(self):
        for rel in ('services/lumenos-control/server/lumenos-control-os-install.service',
                    'services/lumenos-ab/lumenos-os-update.service',
                    'services/lumenos-ab/lumenos-boot-ok.service',
                    'services/lumenos-ab/lumenos-abctl-status@.service'):
            with self.subTest(unit=rel):
                self.assertNotEqual(last(unit(rel), 'PrivateDevices'), 'yes')

    def test_boot_recovery_runs_before_the_trial_verdict_and_retries_a_busy_lock(self):
        u = unit('services/lumenos-update/lumenos-update-recover.service')
        self.assertIn('lumenos-boot-ok.service', ' '.join(u.get('Before', [])).split())
        self.assertEqual(last(u, 'Restart'), 'on-failure')
        final = set(last(u, 'RestartPreventExitStatus', '').split())
        self.assertNotIn(str(U.BUSY_EXIT), final)
        self.assertEqual(final, {'1', '3'})

    def test_settings_reads_the_live_trial_through_the_fixed_status_socket(self):
        helper = unit('services/lumenos-control/server/lumenos-control-updates@.service')
        self.assertEqual(last(helper, 'PrivateDevices'), 'yes', 'the settings parser keeps private devices')
        self.assertIn('AF_UNIX', last(helper, 'RestrictAddressFamilies').split())
        socket = unit('services/lumenos-ab/lumenos-abctl-status.socket')
        self.assertEqual(last(socket, 'ListenStream'), '/run/' + U.LIVE_STATUS_SOCKET)
        self.assertEqual((last(socket, 'SocketUser'), last(socket, 'SocketMode'), last(socket, 'Accept')),
                         ('root', '0600', 'yes'))
        service = unit('services/lumenos-ab/lumenos-abctl-status@.service')
        self.assertEqual(last(service, 'ExecStart'), '/usr/bin/python3 -I /usr/local/sbin/lumenos-abctl live-status')
        self.assertEqual(last(service, 'StandardInput'), 'null', 'no request is read from the caller')
        self.assertEqual(last(service, 'StandardOutput'), 'socket')
        self.assertEqual(writable(service) - {'/tmp', '/var/tmp'}, set(), 'read-only but its private /tmp')
        self.assertEqual(capabilities(service), set())


if __name__ == '__main__':
    unittest.main()
