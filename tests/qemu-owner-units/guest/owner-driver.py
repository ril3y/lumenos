#!/usr/bin/python3 -I
"""Guest-side test driver for tests/qemu-owner-units.py. TEST FIXTURE: never part of an image.

Injected by the host harness into the /etc overlay upper of the QEMU guest's userdata
(/etc/lumenos-qemu-test/) and started by qemu-owner-test.service after lumenos-boot-ok.

It acts exactly as the owner page does: every owner request goes through the image's own
owner-side client (/usr/local/lib/lumenos-control/updates_routes.py Client) from a child
process that has dropped to the lumenos-control user, so the root helper sees real
SO_PEERCRED credentials. It never runs an updater itself. As root it only READS evidence
(systemctl show, journal, state/status files, lumenos-abctl status, which only reads) and
writes that evidence to the results disk, then powers the guest off.

Phase comes from the kernel command line (lumenos.qemutest=<phase>), which the host sets
when it emulates the boot loader; the results disk is lumenos.qemuresults=<ext4 uuid>.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import time
import traceback

HERE = Path('/etc/lumenos-qemu-test')
RESULTS = Path('/run/qemu-results')
CONTROL_LIB = Path('/usr/local/lib/lumenos-control')
SOCKET = '/run/lumenos-control-updates.sock'

OWNER_UNITS = ('lumenos-control-ui-check.service', 'lumenos-control-ui-install.service',
               'lumenos-control-os-check.service', 'lumenos-control-os-install.service')
# The socket-activated settings/status helper: its instances are lumenos-control-updates@N-...
HELPER_TEMPLATE = 'lumenos-control-updates@qemu-probe.service'
OTHER_UNITS = ('lumenos-control-updates.socket', 'lumenos-boot-ok.service', 'lumenos-update-policy.service',
               'lumenos-os-update.service', 'lumenos-update.service', 'lumenos-update.timer',
               'lumenos-os-update.timer')
SHOW = ('Id', 'LoadState', 'ActiveState', 'SubState', 'Result', 'ExecMainStatus', 'ExecMainCode', 'ConditionResult', 'ConditionTimestampMonotonic',
        'InvocationID', 'ExecMainStartTimestampMonotonic', 'ExecMainExitTimestampMonotonic', 'User', 'Group',
        'NoNewPrivileges', 'CapabilityBoundingSet', 'AmbientCapabilities', 'ProtectSystem', 'ProtectHome',
        'ReadWritePaths', 'ReadOnlyPaths', 'InaccessiblePaths', 'PrivateDevices', 'DevicePolicy',
        'DeviceAllow', 'PrivateTmp', 'PrivateNetwork', 'RestrictAddressFamilies', 'RuntimeDirectory',
        'StateDirectory', 'UMask', 'MemoryMax', 'TasksMax', 'MemoryPeak', 'TasksCurrent',
        'SystemCallErrorNumber', 'RestrictNamespaces', 'MemoryDenyWriteExecute')
# Durable state the steps are expected to touch (read here only as evidence).
STATE_FILES = ('/etc/lumenos/update.conf', '/etc/lumenos/developer.json', '/etc/lumenos/developer-floors.json',
               '/var/lib/lumenos-update/developer-floors.json', '/var/lib/lumenos-update/state.json',
               '/var/lib/lumenos-update/status-ui.json', '/lumenos/userdata/os-update/state.json',
               '/lumenos/userdata/os-update/status.json', '/var/lib/lumenos-control-updates/job.json',
               '/run/lumenos-os-update/layout.json', '/etc/lumenos/update-dispatch')
SMALL = 64 * 1024


def now():
    return time.time()


def run(argv, timeout=60, **kw):
    try:
        r = subprocess.run(argv, capture_output=True, timeout=timeout, **kw)
        return {'argv': argv, 'rc': r.returncode, 'out': r.stdout.decode('utf-8', 'replace')[-20000:],
                'err': r.stderr.decode('utf-8', 'replace')[-4000:], 'out_truncated':len(r.stdout)>20000, 'err_truncated':len(r.stderr)>4000}
    except (OSError, subprocess.SubprocessError) as exc:
        return {'argv': argv, 'rc': None, 'error': repr(exc)}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def file_fact(path):
    p = Path(path)
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return {'path': path, 'exists': False}
    except OSError as exc:
        return {'path': path, 'error': repr(exc)}
    fact = {'path': path, 'exists': True, 'mode': oct(st.st_mode), 'uid': st.st_uid, 'gid': st.st_gid,
            'size': st.st_size, 'mtime': st.st_mtime, 'nlink': st.st_nlink, 'inode': st.st_ino, 'device': st.st_dev}
    if p.is_file() and not p.is_symlink():
        try:
            raw = p.read_bytes() if st.st_size <= SMALL else b''
            fact['sha256'] = sha256_file(p)
            if raw:
                text = raw.decode('utf-8', 'replace')
                # developer.json holds only public trust data; keep it whole for evidence.
                fact['text'] = text
        except OSError as exc:
            fact['read_error'] = repr(exc)
    return fact


def show(unit):
    r = run(['systemctl', 'show', unit, '--no-pager', '-p', ','.join(SHOW)])
    props = {}
    for line in r.get('out', '').splitlines():
        k, _, v = line.partition('=')
        props[k] = v
    return props


def journal_for(unit=None, invocation=None, since=None, lines=300):
    argv = ['journalctl', '-b', '--no-pager', '-o', 'short-monotonic', '-n', str(lines)]
    if invocation:
        argv += ['_SYSTEMD_INVOCATION_ID=' + invocation]
    elif unit:
        argv += ['-u', unit]
    if since:
        argv += ['--since', since]
    return run(argv).get('out', '')


class Evidence:
    def __init__(self, phase):
        self.dir = RESULTS / phase
        self.dir.mkdir(parents=True, exist_ok=True)
        self.steps = self.dir / 'steps.jsonl'
        self.summary = []

    def write(self, name, value):
        tmp = self.dir / (name + '.tmp')
        tmp.write_text(json.dumps(value, indent=1, sort_keys=True, default=str) + '\n')
        os.replace(tmp, self.dir / name)
        self.sync()

    def step(self, record):
        record.setdefault('t', now())
        with open(self.steps, 'a') as f:
            f.write(json.dumps(record, sort_keys=True, default=str) + '\n')
            f.flush()
            os.fsync(f.fileno())
        self.summary.append({k: record.get(k) for k in ('step', 'verdict', 'error', 'outcome', 'unit_result',
                                                         'exec_main_status', 'detail', 'mode')})
        self.write('summary.json', self.summary)
        print('qemu-owner-test: %s' % json.dumps(self.summary[-1], default=str), flush=True)

    def sync(self):
        os.sync()


def load_client_class(timeout_override=None):
    spec = importlib.util.spec_from_file_location('owner_updates_routes', CONTROL_LIB / 'updates_routes.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if timeout_override:
        # DIAGNOSTIC ONLY (probe phase): measure how long the real helper takes under TCG when the
        # owner client's 30 s socket timeout would cut it off. Never used by the install/trial steps.
        import socket as real

        class Patient(real.socket):
            def settimeout(self, _value):
                super().settimeout(timeout_override)
        module.socket = type('socket_module', (), {'socket': Patient, 'AF_UNIX': real.AF_UNIX,
                                                    'SOCK_STREAM': real.SOCK_STREAM, 'SOL_SOCKET': real.SOL_SOCKET,
                                                    'SO_PEERCRED': real.SO_PEERCRED})
    return module.Client


def owner_call(op, value=None, timeout=360, timeout_override=None):
    """One owner-page request, from a child running as lumenos-control (real peer creds)."""
    user = pwd.getpwnam('lumenos-control')
    rfd, wfd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(rfd)
        out = {}
        try:
            os.setgroups([user.pw_gid])
            os.setresgid(user.pw_gid, user.pw_gid, user.pw_gid)
            os.setresuid(user.pw_uid, user.pw_uid, user.pw_uid)
            out['peer'] = {'uid': os.getuid(), 'euid': os.geteuid(), 'gid': os.getgid(), 'groups': os.getgroups()}
            Client = load_client_class(timeout_override)
            t0 = time.monotonic()
            try:
                out['result'] = Client(SOCKET)._call(op, value)
                out['ok'] = True
            except ValueError as exc:
                out['ok'] = False
                out['error'] = str(exc)
            finally:
                out['seconds'] = round(time.monotonic() - t0, 2)
        except BaseException as exc:  # noqa: BLE001 - report everything from the child
            out['ok'] = False
            out['error'] = 'driver-child: ' + repr(exc)
            out['traceback'] = traceback.format_exc()
        os.write(wfd, json.dumps(out, default=str).encode())
        os._exit(0)
    os.close(wfd)
    raw = b''
    deadline = now() + timeout
    while True:
        chunk = os.read(rfd, 65536)
        if not chunk:
            break
        raw += chunk
        if now() > deadline:
            break
    os.close(rfd)
    os.waitpid(pid, 0)
    try:
        return json.loads(raw)
    except ValueError:
        return {'ok': False, 'error': 'driver: unreadable child reply', 'raw': raw[:2000].decode('utf-8', 'replace')}


SANDBOX_KEYS = ('User', 'Group', 'StateDirectory', 'StateDirectoryMode', 'RuntimeDirectory', 'RuntimeDirectoryMode',
                'RuntimeDirectoryPreserve', 'UMask', 'NoNewPrivileges', 'CapabilityBoundingSet', 'PrivateNetwork',
                'PrivateTmp', 'PrivateDevices', 'ProtectSystem', 'ReadWritePaths', 'ProtectHome',
                'ProtectKernelTunables', 'ProtectKernelModules', 'ProtectKernelLogs', 'ProtectControlGroups',
                'RestrictNamespaces', 'RestrictAddressFamilies', 'LockPersonality', 'MemoryDenyWriteExecute',
                'SystemCallFilter', 'SystemCallErrorNumber', 'MemoryMax', 'TasksMax', 'DeviceAllow', 'DevicePolicy')
DIAG_SETTINGS = r'''
import importlib.machinery, importlib.util, json, sys, traceback
loader = importlib.machinery.SourceFileLoader('lumenos_update_diag', '/usr/local/sbin/lumenos-update')
module = importlib.util.module_from_spec(importlib.util.spec_from_loader('lumenos_update_diag', loader))
loader.exec_module(module)
try:
    with module.mutation():
        module._settings_command(sys.argv[1])
    print('DIAG: settings command succeeded in the copied sandbox')
except BaseException:
    traceback.print_exc()
'''


def diagnose_in_sandbox(unit_file_unit, code, args, stdin=b''):
    """DIAGNOSTIC ONLY, after an owner-path failure: rerun the failing updater call under the SAME
    [Service] sandbox lines (copied verbatim from the installed unit with systemd-run) to obtain the
    traceback the owner reply collapses into a code. Not an owner-unit result; never a substitute."""
    text = run(['systemctl', 'cat', '--no-pager', unit_file_unit]).get('out', '')
    props, section = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('['):
            section = line
        elif section == '[Service]' and '=' in line and not line.startswith('#'):
            key = line.split('=', 1)[0]
            if key in SANDBOX_KEYS:
                props += ['-p', line]
    argv = ['systemd-run', '--wait', '--pipe', '--collect', '--quiet', '--service-type=exec', *props,
            '/usr/bin/python3', '-I', '-c', code, *args]
    r = run(argv, timeout=120, input=stdin)
    return {'argv': argv, 'rc': r.get('rc'), 'stdout': r.get('out'), 'stderr': r.get('err'), 'error': r.get('error')}


def load_policy():
    spec = importlib.util.spec_from_file_location('driver_updates_policy', CONTROL_LIB / 'updates_policy.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FLOORS = '/var/lib/lumenos-update/developer-floors.json'


def select_variant(fixture, name):
    """TEST FIXTURE control: ask the harness's channel server to serve variant <name> at the
    configured developer channel URL (same origin, private CA). Not an owner operation."""
    import ssl
    import urllib.request
    from urllib.parse import urlsplit
    endpoint = fixture['developer_endpoint']
    origin = urlsplit(endpoint['url'])
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=endpoint['ca']['pem'])
    url = '%s://%s/harness/select/%s' % (origin.scheme, origin.netloc, name)
    try:
        with urllib.request.urlopen(url, context=context, timeout=20) as r:
            return {'url': url, 'status': r.status, 'body': r.read(200).decode('ascii', 'replace')}
    except Exception as exc:  # noqa: BLE001
        return {'url': url, 'error': repr(exc)}


def floor_rows(raw):
    try:
        return json.loads(raw).get('sources')
    except (TypeError, ValueError, AttributeError):
        return None


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def read_job():
    try:
        return json.loads(Path('/var/lib/lumenos-control-updates/job.json').read_text())
    except (OSError, ValueError):
        return None


def control_block():
    # lumenos-abctl status only reads the control block (no write path is reachable from it).
    r = run(['/usr/bin/python3', '-I', '/usr/local/sbin/lumenos-abctl', 'status'])
    try:
        return json.loads(r.get('out') or 'null')
    except ValueError:
        return {'raw': r}


def boot_facts():
    cmdline = Path('/proc/cmdline').read_text().strip()
    words = dict(w.split('=', 1) for w in cmdline.split() if '=' in w)
    return {'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(), 'cmdline': cmdline,
            'slot': words.get('lumenos.slot'), 'uptime': Path('/proc/uptime').read_text().split()[0],
            'control_block': control_block(), 'time': now()}


def state_snapshot():
    return [file_fact(p) for p in STATE_FILES]


class Driver:
    def __init__(self, phase, fixture):
        self.phase, self.fixture = phase, fixture
        self.ev = Evidence(phase)

    # -- evidence --------------------------------------------------------------------------
    def failed_units_check(self,step):
        failed=run(['systemctl','--failed','--no-pager','--plain','--no-legend'])
        names=[line.split()[0] for line in failed.get('out','').splitlines() if line.strip()]
        classification=self.upgrade_contract().failed_unit_classification(names,self.fixture.get('failed_unit_policy'),self.fixture.get('case','none'),self.phase)
        self.ev.step({'step':step,'verdict':'pass' if failed.get('rc')==0 and not failed.get('out_truncated') and classification['valid'] and not classification['unexpected'] else 'FAIL','detail':{'query':failed,'classification':classification}})
        for unit,reason in classification['virtual'].items():
            self.ev.step({'step':'virtual-unqualified-'+unit,'verdict':'UNQUALIFIED','detail':{'unit':unit,'reason':reason}})
        for unit,reason in classification['negative'].items():
            self.ev.step({'step':'expected-negative-unit-'+unit,'verdict':'info','detail':{'unit':unit,'reason':reason,'separate_policy_judgment_required':True}})
        return failed,classification

    def environment(self):
        image = {}
        for path in ('/usr/local/sbin/lumenos-update', '/usr/local/sbin/lumenos-os-update',
                     '/usr/local/sbin/lumenos-abctl', '/usr/local/lib/lumenos-control/updates_policy.py',
                     '/usr/local/lib/lumenos-control/update-helper.py', '/usr/local/lib/lumenos-control/update-worker.py',
                     '/usr/local/lib/lumenos-control/updates_routes.py', '/usr/share/lumenos/update/allowed_signers',
                     '/usr/share/lumenos/update/os-update.conf', '/usr/share/lumenos/update/update-dispatch',
                     '/usr/share/lumenos/layout'):
            image[path] = file_fact(path)
        for d in ('/usr/local/lib/lumenos-update',):
            for p in sorted(Path(d).glob('*.py')):
                image[str(p)] = file_fact(str(p))
        units = {u: show(u) for u in OWNER_UNITS + (HELPER_TEMPLATE,) + OTHER_UNITS}
        unit_files = {u: run(['systemctl', 'cat', '--no-pager', u]).get('out', '') for u in
                      OWNER_UNITS + ('lumenos-control-updates@.service', 'lumenos-control-updates.socket',
                                     'lumenos-boot-ok.service', 'qemu-owner-test.service')}
        failed,classification=self.failed_units_check('failed-units-checked')
        env = {'boot': boot_facts(), 'control_identity':{'uid':pwd.getpwnam('lumenos-control').pw_uid,'gid':pwd.getpwnam('lumenos-control').pw_gid},
               'mirror_identity':{'uid':pwd.getpwnam('mirror').pw_uid,'gid':pwd.getpwnam('mirror').pw_gid}, 'image_files': image, 'units': units, 'unit_files': unit_files,
               'failed_units':failed.get('out'),'failed_unit_classification':classification,
               'health_units': {u: run(['systemctl', 'is-active', u]).get('out', '').strip() for u in
                                self.fixture['image_default_health_units']},
               'network': run(['ip', '-brief', 'addr']).get('out'),
               'routes': run(['ip', 'route']).get('out'),
               'resolv': file_fact('/etc/resolv.conf'),
               'mounts': Path('/proc/self/mountinfo').read_text(),
               'slots': run(['ls', '-la', '--time-style=+%s', '/lumenos/userdata/slots',
                             '/lumenos/userdata/slots/a', '/lumenos/userdata/slots/b']).get('out'),
               'slot_b_tree': run(['find', '/lumenos/userdata/slots/b', '-maxdepth', '6', '-printf',
                                   '%M %u:%g %p\n']).get('out'),
               'state': state_snapshot(),
               'boot_ok_journal': journal_for('lumenos-boot-ok.service'),
               'failed_unit_journals': {u: journal_for(u, lines=60) for u in
                                        ('lumenos-update-policy.service', 'mirror-firstboot.service', 'ssh.service')},
               'fixture': self.fixture}
        self.ev.write('environment.json', env)
        return env

    def unit_evidence(self, unit):
        props = show(unit)
        return {'show': props, 'journal': journal_for(invocation=props.get('InvocationID')) if props.get('InvocationID')
                else journal_for(unit)}

    # -- owner operations -----------------------------------------------------------------
    def status(self):
        return owner_call('status')

    def settings_step(self, name, op, value=None, expect_ok=True):
        before = state_snapshot()
        t0 = now()
        reply = owner_call(op, value)
        record = {'step': name, 'op': op, 'request': value, 'reply': reply, 'state_before': before,
                  'state_after': state_snapshot(), 'elapsed': now() - t0,
                  'helper_template': show(HELPER_TEMPLATE),
                  'helper_journal': run(['journalctl', '-b', '--no-pager', '-o', 'short-monotonic', '-n', '80',
                                         '-u', 'lumenos-control-updates@*']).get('out', ''),
                  'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                  'control_block': control_block()}
        record['verdict'] = 'pass' if reply.get('ok') == expect_ok else 'FAIL'
        record['error'] = reply.get('error')
        record['seconds'] = reply.get('seconds')
        if not reply.get('ok'):
            stdin = b'' if value is None else json.dumps(value, separators=(',', ':')).encode()
            diag = diagnose_in_sandbox('lumenos-control-updates@.service', DIAG_SETTINGS, [op], stdin)
            record['diagnostic'] = diag
            tail = [l for l in (diag.get('stdout') or '').splitlines() + (diag.get('stderr') or '').splitlines() if l.strip()]
            record['detail'] = tail[-1] if tail else None
        self.ev.step(record)
        return reply

    def job_step(self, name, op, timeout, expect_outcome=None):
        """Request a background job exactly like the owner page, then wait for its outcome.

        If the owner request is refused only because the helper's fixed 5 s status deadline
        cannot be met under TCG (update_command_unavailable / update_status_unavailable), a
        second, explicitly labelled '<step>-unit-direct' record queues the job with the image's
        own updates_policy Store and starts the SAME unit through Backend.start, exactly as the
        helper would after admission. The unit, worker, updater and sandbox are unchanged; only
        the helper's admission view is skipped. Verdicts from it are marked mode=unit-direct.
        """
        before = state_snapshot()
        status_before = self.status()
        t0 = now()
        reply = owner_call(op)
        job = (reply.get('result') or {}).get('job') if reply.get('ok') else None
        record = self.wait_job(name, op, job, timeout, t0, before, owner_reply=reply)
        record.update(mode='owner', reply=reply, status_before=status_before)
        record['error'] = reply.get('error') if not reply.get('ok') else record['last_error']
        self.verdict(record, expect_outcome)
        self.ev.step(record)
        if not self.fixture.get('upgrade') and not reply.get('ok') and reply.get('error') in ('update_command_unavailable', 'update_status_unavailable'):
            before = state_snapshot()
            t0 = now()
            job, start_error = self.direct_start(op)
            record = self.wait_job(name + '-unit-direct', op, job, timeout, t0, before)
            record.update(mode='unit-direct', reason='owner dispatch refused %s (TCG vs fixed 5 s status deadline)'
                          % reply.get('error'), start_error=start_error)
            record['error'] = start_error or record['last_error']
            self.verdict(record, expect_outcome)
            self.ev.step(record)
        return record

    @staticmethod
    def verdict(record, expect_outcome):
        if expect_outcome is None:
            record['verdict'] = 'info'
        else:
            record['verdict'] = 'pass' if record['outcome'] in expect_outcome else 'FAIL'

    def direct_start(self, op):
        try:
            P = load_policy()
            controller = P.Controller()
            with controller.store.lock():
                job = {'id': os.urandom(16).hex(), 'op': op, 'boot': controller.boot(), 'phase': 'queued',
                       'requested_at': time.time(), 'requested_mono': time.monotonic(), 'finished_at': None,
                       'outcome': None}
                controller.store.write(job)
                controller.backend.start(op)
            return job, None
        except Exception as exc:  # noqa: BLE001
            return None, 'direct start failed: %r' % (exc,)

    def wait_job(self, name, op, job, timeout, t0, before, owner_reply=None):
        unit = {'check': OWNER_UNITS[0], 'install': OWNER_UNITS[1], 'os-check': OWNER_UNITS[2],
                'os-install': OWNER_UNITS[3]}[op]
        side = 'os' if op.startswith('os-') else 'ui'
        record = {'step': name, 'op': op, 'unit': unit, 'state_before': before, 'boot_before': boot_facts()}
        polls, final_job = [], None
        if job:
            if op == 'os-install':
                # The install unit reboots the guest on success: say so before it can happen.
                self.ev.write('install-in-flight.json', {'schema':2,'phase':self.phase,'mode':'owner' if owner_reply else 'unit-direct',
                    'op':op,'job':job,'step':name,'boot':boot_facts(),'time':now(),'monotonic':time.monotonic(),
                    'owner_reply':owner_reply,'owner_uid':pwd.getpwnam('lumenos-control').pw_uid})
            while now() - t0 < timeout:
                time.sleep(5)
                cur = read_job() or {}
                st = self.status() if len(polls) % 6 == 0 else None
                view = (((st or {}).get('result') or {}).get(side) or {})
                polls.append({'t': round(now() - t0), 'job_phase': cur.get('phase'),
                              'owner_status': None if st is None else (view.get('state') if st.get('ok') else st.get('error')),
                              'progress': (view.get('progress') or {}).get('phase'),
                              'bytes': (view.get('progress') or {}).get('bytes_done'),
                              'unit': show(unit).get('ActiveState')})
                if cur.get('id') == job['id'] and cur.get('phase') in ('done', 'failed'):
                    final_job = cur
                    break
            for _ in range(12):  # let systemd record the unit result
                if show(unit).get('ActiveState') not in ('activating', 'deactivating'):
                    break
                time.sleep(5)
        status_after = self.status()
        evidence = self.unit_evidence(unit) if job else {'show': {}, 'journal': '', 'note': 'no job: unit not started'}
        record.update({'job': job, 'final_job': final_job, 'polls': polls[-60:], 'status_after': status_after,
                       'unit_evidence': evidence, 'state_after': state_snapshot(),
                       'boot_after': boot_facts(), 'elapsed': round(now() - t0)})
        view = (((status_after or {}).get('result') or {}).get(side) or {})
        record['outcome'] = (final_job or {}).get('outcome')
        record['view_state'] = view.get('state') if status_after.get('ok') else 'owner status: ' + str(status_after.get('error'))
        record['last_error'] = (view.get('progress') or {}).get('last_error') or self.status_doc_error(side)
        props = record['unit_evidence']['show']
        record['unit_result'], record['exec_main_status'] = props.get('Result'), props.get('ExecMainStatus')
        record['detail'] = self.updater_error(side)
        return record

    @staticmethod
    def status_doc_error(side):
        path = '/lumenos/userdata/os-update/status.json' if side == 'os' else '/var/lib/lumenos-update/status-ui.json'
        try:
            return json.loads(Path(path).read_text()).get('last_error')
        except (OSError, ValueError):
            return None

    @staticmethod
    def updater_error(side):
        """Unredacted last_error the updater saved (root-readable state; evidence only)."""
        path = '/lumenos/userdata/os-update/state.json' if side == 'os' else '/var/lib/lumenos-update/state.json'
        try:
            state = json.loads(Path(path).read_text())
        except (OSError, ValueError) as exc:
            return 'state unreadable: %r' % (exc,)
        if side == 'ui':
            state = (state.get('components') or {}).get('ui') or {}
        return state.get('last_error')

    def tcg_speed(self):
        """DIAGNOSTIC: how long the updater's held-inode start costs here (helper deadline is 5 s)."""
        timing = {}
        for name, argv in (('python-pass', ['/usr/bin/python3', '-I', '-c', 'pass']),
                           ('stdlib-imports-no-pycache', ['/usr/bin/python3', '-I', '-B', '-X', 'pycache_prefix=/dev/null', '-c',
                                                          'import urllib.request, ssl, json, tempfile, inspect, tarfile, argparse, subprocess']),
                           ('stdlib-imports-with-pycache', ['/usr/bin/python3', '-I', '-B', '-c',
                                                            'import urllib.request, ssl, json, tempfile, inspect, tarfile, argparse, subprocess']),
                           ('ui-updater-status', ['/usr/bin/python3', '-I', '-B', '-X', 'pycache_prefix=/dev/null',
                                                  '/usr/local/sbin/lumenos-update', 'status', '--component', 'ui']),
                           ('ui-updater-status-again', ['/usr/bin/python3', '-I', '-B', '-X', 'pycache_prefix=/dev/null',
                                                  '/usr/local/sbin/lumenos-update', 'status', '--component', 'ui']),
                           ('ui-updater-status-json', ['/usr/bin/python3', '-I', '-B', '-X', 'pycache_prefix=/dev/null',
                                                  '/usr/local/sbin/lumenos-update', 'status', '--json', '--component', 'ui'])):
            t0 = time.monotonic()
            r = run(argv, timeout=120)
            timing[name] = {'seconds': round(time.monotonic() - t0, 2), 'rc': r.get('rc'), 'err': r.get('err', '')[-300:]}
        self.ev.step({'step': 'diagnostic-tcg-speed', 'verdict': 'info', 'detail': timing})

    # -- phases ---------------------------------------------------------------------------
    def run_probe(self):
        self.environment()
        self.ev.step({'step': 'status', 'reply': self.status(), 'verdict': 'info'})
        self.tcg_speed()
        for op in ('status', 'settings'):
            reply = owner_call(op, timeout_override=300)
            self.ev.step({'step': 'diagnostic-%s-patient-client' % op, 'reply': reply, 'verdict': 'info',
                          'detail': {'seconds': reply.get('seconds'), 'ok': reply.get('ok'), 'error': reply.get('error')},
                          'helper_journal': run(['journalctl', '-b', '--no-pager', '-o', 'short-monotonic', '-n', '60',
                                                 '-u', 'lumenos-control-updates@*']).get('out', '')})

    def privileged_tools_step(self):
        """The running slot keeps Debian's setuid/setgid/sticky modes, and sudo really elevates the login
        user far enough to ask for a password (without setuid it refuses before asking)."""
        want = {'/usr/bin/sudo': 0o4755, '/usr/bin/su': 0o4755, '/usr/bin/passwd': 0o4755,
                '/usr/sbin/unix_chkpwd': 0o2755, '/tmp': 0o1777, '/var/tmp': 0o1777}
        got = {}
        for path in want:
            try:
                got[path] = oct(stat.S_IMODE(os.lstat(path).st_mode))
            except OSError as exc:
                got[path] = repr(exc)
        sudo = run(['runuser', '-u', 'mirror', '--', 'sudo', '-n', 'true'], timeout=30)
        text = (sudo.get('err') or '') + (sudo.get('out') or '')
        elevates = 'password is required' in text and 'setuid' not in text
        ok = all(got[p] == oct(m) for p, m in want.items()) and elevates
        self.ev.step({'step': 'privileged-tools', 'verdict': 'pass' if ok else 'FAIL',
                      'detail': {'modes': got, 'sudo_rc': sudo.get('rc'), 'sudo_says': text.strip()[-200:],
                                 'sudo_elevates': elevates}})

    def upgrade_contract(self):
        spec=importlib.util.spec_from_file_location('real_upgrade_contract',HERE/'upgrade-contract.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

    def policy_snapshot(self):
        return {'unit':show('lumenos-update-policy.service'),
                'source':file_fact('/usr/share/lumenos/update/update-dispatch'),
                'installer':file_fact('/usr/share/lumenos/update/update-policy'),
                'target':file_fact('/etc/lumenos/update-dispatch'),
                'dropins':{c:file_fact('/etc/systemd/system/'+unit+'.service.d/50-owner-automatic-policy.conf')
                           for c,unit in (('ui','lumenos-update'),('os','lumenos-os-update'))}}

    def upgrade_policy(self,name,expected=None):
        snapshot=self.policy_snapshot();contract=self.upgrade_contract()
        expected=expected or (snapshot['source'].get('sha256') if self.phase=='seed' else None)
        ok=contract.policy_ok(snapshot,expected)
        self.ev.step({'step':name,'verdict':'pass' if ok else 'FAIL','detail':{'expected_guard_sha256':expected,**snapshot}})
        return snapshot,ok

    def run_seed(self):
        env=self.environment();expected=self.fixture['upgrade']['previous_dispatch_sha256']
        snapshot,ok=self.upgrade_policy('upgrade-previous-policy-produced-by-unit',expected)
        ok=ok and snapshot['source'].get('sha256')==expected
        self.ev.write('previous-policy.json',snapshot)
        if self.fixture.get('fallback_image'):
            self.ev.step({'step':'upgrade-real-inactive-fallback','verdict':'info','detail':{'input':self.fixture['fallback_image'],'slot_json':file_fact('/lumenos/userdata/slots/b/slot.json'),
                         'cross_baseline_executed':False,'cross_baseline_qualified':False}})
        # Capture identity/metadata, never host-preseeded dispatcher/drop-in bytes.
        upper=Path('/lumenos/userdata/data/etc/upper');inventory={}
        for index,path in enumerate(upper.rglob('*')):
            if index>=8192:raise ValueError('previous /etc inventory exceeds entry budget')
            st=path.lstat()
            if stat.S_ISREG(st.st_mode) and st.st_size>32*1024*1024:raise ValueError('previous /etc inventory file exceeds budget')
            row={'mode':oct(st.st_mode),'uid':st.st_uid,'gid':st.st_gid,'inode':st.st_ino,'size':st.st_size}
            if stat.S_ISREG(st.st_mode):row['sha256']=sha256_file(path)
            elif stat.S_ISLNK(st.st_mode):row['link']=os.readlink(path)
            inventory[str(path.relative_to(upper))]=row
        self.ev.write('previous-etc-inventory.json',inventory)
        self.ev.step({'step':'upgrade-real-previous-boot','verdict':'pass' if ok and env['boot'].get('slot')=='a' else 'FAIL',
                      'detail':{'previous_release':self.fixture['upgrade']['previous_version'],'policy':snapshot,
                                'seed_history':self.fixture['upgrade']['seed_history'],'next_must_preserve_baseline_guard':True,
                                'fresh_next_boot_covered':False,'fresh_next_gate':self.fixture['upgrade']['fresh_next_gate'],
                                'firstboot':env['failed_unit_journals'].get('mirror-firstboot.service'),
                                'provisioning_qualified':False,'boundary':'Actual firstboot attempted; QEMU lacks Mirror vendor/MIRRORBOOT hardware. Only actual policy installation qualifies here.'}})

    def run_policy_foreign_trial(self,env):
        policy=self.policy_snapshot();boot=env['boot'];block=(boot.get('control_block')or{}).get('state')or{}
        unit=show('lumenos-boot-ok.service');document=read_json('/lumenos/userdata/os-update/status.json') or {}
        reply=self.status();view=(reply.get('result')or{}).get('os')or{}
        poison=read_json('/run/lumenos-qemu-policy-poison.json')
        contract=self.upgrade_contract();matches=contract.poison_matches(policy,poison,self.fixture['upgrade']['previous_dispatch_sha256'])
        qualified=contract.foreign_trial_ok(policy,unit,document,block,boot.get('slot'),reply,poison,self.fixture['upgrade']['previous_dispatch_sha256'])
        self.ev.step({'step':'upgrade-foreign-policy-refused-and-trial-judged','verdict':'pass' if qualified else 'FAIL',
                      'detail':{'policy':policy,'boot_ok':unit,'status':document,'control':block,'owner':reply,
                                'negative_fixture':poison,'poison_matches_live_guard':matches,
                                'boundary':'Foreign persistent guard is an explicit negative fixture; reboot is runtime-masked to observe truthful refusal.'}})

    def run_committed_foreign(self):
        env=self.environment();self.privileged_tools_step();policy=self.policy_snapshot()
        unit=show('lumenos-boot-ok.service');status=read_json('/lumenos/userdata/os-update/status.json') or {}
        reply=self.status();view=(reply.get('result')or{}).get('os')or{}
        poison=read_json('/run/lumenos-qemu-policy-poison.json')
        before=control_block();observations=[];started=time.monotonic()
        for _ in range(10):
            jobs=run(['systemctl','list-jobs','--no-pager','--no-legend','--plain'])
            observations.append({'jobs':jobs,'control':control_block()});time.sleep(.5)
        after=control_block();state=(after or{}).get('state')or{}
        masks={name:show(name) for name in ('reboot.target','systemd-reboot.service')}
        seconds=time.monotonic()-started
        contract=self.upgrade_contract();matches=contract.poison_matches(policy,poison,self.fixture['upgrade']['previous_dispatch_sha256'])
        qualified=contract.committed_foreign_ok(policy,unit,status,reply,poison,self.fixture['upgrade']['previous_dispatch_sha256'],before,after,observations,masks,seconds)
        self.ev.step({'step':'upgrade-committed-policy-refused-without-reboot','verdict':'pass' if qualified else 'FAIL',
                      'detail':{'policy':policy,'boot_ok':unit,'owner':reply,'status':status,'negative_fixture':poison,
                                'poison_matches_live_guard':matches,'before':before,'after':after,'observations':observations,'observation_seconds':seconds,'reboot_masks':masks,
                                'boundary':'Committed boot; no reboot mask; policy refusal must not change control or queue reboot.'}})

    def run_rollback(self):
        env=self.environment();seed=read_json(str(RESULTS/'seed/previous-policy.json')) or {}
        snapshot,ok=self.upgrade_policy('upgrade-old-root-policy-after-rollback',(seed.get('target')or{}).get('sha256'))
        boot=env['boot'];block=(boot.get('control_block')or{}).get('state')or{}
        unit=show('lumenos-boot-ok.service');reply=self.status()
        version=((reply.get('result')or{}).get('os')or{}).get('installed')
        judged=self.upgrade_contract().judged(unit,block,boot.get('slot'),'a')
        self.ev.step({'step':'upgrade-old-root-trial-judged','verdict':'pass' if ok and judged and self.upgrade_contract().rollback_owner_ok(reply,self.fixture['upgrade']['previous_version']) else 'FAIL',
                      'detail':{'boot_ok':unit,'control':block,'policy':snapshot,'installed':version,'owner_status':reply,
                                'boundary':'Host arms the unchanged old slot as a trial; this is policy/boot compatibility, not an owner downgrade or forced-failure rollback qualification.'}})

    def run_install(self):
        fx = self.fixture
        self.environment()
        if fx.get('upgrade'):
            seed=read_json(str(RESULTS/'seed/previous-policy.json')) or {}
            _,good=self.upgrade_policy('upgrade-previous-etc-still-installed',(seed.get('target')or{}).get('sha256'))
            if not good:return
            self.ev.step({'step':'upgrade-previous-privileged-tools','verdict':'info','detail':{'sudo':file_fact('/usr/bin/sudo'),'historical_baseline_only':True}})
        else:
            self.privileged_tools_step()
            self.upgrade_policy('fresh-policy-produced-by-unit',fx['fresh_policy_sha256'])
        self.tcg_speed()
        st = self.status()
        self.ev.step({'step': 'owner-status', 'reply': st, 'verdict': 'pass' if st.get('ok') else 'FAIL',
                      'error': st.get('error'),
                      'detail': {'os_admitted': ((st.get('result') or {}).get('os') or {}).get('admitted'),
                                 'os_reason': ((st.get('result') or {}).get('os') or {}).get('reason')}})
        got = self.settings_step('settings-get', 'settings')
        rev = lambda doc, key: (((doc.get('result') or {}).get(key) or {}).get('revision'))
        auto_rev = rev(got, 'automatic') or 0
        auto = {'ui': {'auto_install': False, 'install_hours': ''},
                'os': {'auto_install': False, 'install_hours': fx['automatic_os_install_hours']}}
        self.settings_step('settings-automatic-save', 'settings-automatic',
                           {'expected_revision': auto_rev, 'components': auto})
        if fx.get('network'):
            self.job_step('ui-check-stable', 'check', 900, expect_outcome=('checked',))
            self.job_step('os-check-stable', 'os-check', 900, expect_outcome=('checked',))
        else:
            self.ev.step({'step': 'stable-checks', 'verdict': 'SKIP', 'detail': 'network disabled by harness'})
        got = self.settings_step('settings-get-2', 'settings')
        dev_rev = rev(got, 'developer') or 0
        self.settings_step('settings-developer-save', 'settings-developer',
                           {'expected_revision': dev_rev, 'enabled': True,
                            'components': {'ui': None, 'os': fx['developer_endpoint']}})
        got = self.settings_step('settings-get-3', 'settings')
        dev = ((got.get('result') or {}).get('developer') or {})
        self.ev.step({'step': 'developer-settings-effective', 'detail': dev,
                      'verdict': 'pass' if dev.get('enabled') is True else 'FAIL'})
        rec = self.job_step('os-check-developer', 'os-check', 900, expect_outcome=('checked',))
        floors = [file_fact(p) for p in ('/var/lib/lumenos-update/developer-floors.json',
                                         '/etc/lumenos/developer-floors.json')]
        self.ev.step({'step': 'developer-floor-persisted', 'detail': floors,
                      'verdict': 'pass' if any(f.get('exists') for f in floors) else 'FAIL'})
        # Carried to the trial boot (slot b) for the cross-slot replay-floor gate.
        self.ev.write('floor-slot-a.json', {'boot': boot_facts(), 'floor': file_fact(FLOORS)})
        st = self.status()
        osv = ((st.get('result') or {}).get('os') or {})
        doc = read_json('/lumenos/userdata/os-update/status.json') or {}
        offer = {k: osv.get(k) for k in ('state', 'installed', 'available', 'has_update', 'can_install', 'reason')}
        offer.update(owner_status_error=st.get('error'), status_doc={k: doc.get(k) for k in
                     ('phase', 'result', 'current', 'available', 'last_error')})
        available = osv.get('available') if st.get('ok') else doc.get('available')
        self.ev.step({'step': 'os-offer', 'detail': offer, 'mode': 'owner' if st.get('ok') else 'status-file',
                      'verdict': 'pass' if available == fx['developer_version'] and (osv.get('can_install') or (not fx.get('upgrade') and not st.get('ok')))
                      else 'FAIL'})
        case = fx.get('case', 'none')
        if case == 'refused-reboot':
            # NEGATIVE-CASE FIXTURE: a runtime-only mask makes the updater's `systemctl reboot` fail.
            masked = run(['systemctl', 'mask', '--runtime', 'reboot.target', 'systemd-reboot.service'])
            self.ev.step({'step': 'case-refused-reboot-mask', 'verdict': 'info', 'detail': masked})
        rec = self.job_step('os-install-developer', 'os-install', 7200,
                            expect_outcome=('failed',) if case == 'immutable-leftover' else ('staged',))
        # Reaching here means the install unit did not reboot the guest.
        cb = (control_block() or {}).get('state') or {}
        doc = read_json('/lumenos/userdata/os-update/status.json') or {}
        tree = run(['find', '/lumenos/userdata/slots', '-maxdepth', '2', '-printf', '%M %u:%g %s %p\n']).get('out')
        facts = {'control_block': cb, 'status_doc': {k: doc.get(k) for k in ('phase', 'result', 'last_error')},
                 'job_outcome': rec.get('outcome'), 'slots': tree,
                 'immutable_listing': run(['lsattr', '-R', '/lumenos/userdata/slots/b']).get('out', '')[-3000:]}
        if case == 'refused-reboot':
            # Truthful reporting: the trial is armed, and the page must not claim a reboot is underway.
            ok = cb.get('trial') == 'b' and doc.get('phase') != 'rebooting'
            self.ev.step({'step': 'case-refused-reboot-truthful', 'verdict': 'pass' if ok else 'FAIL', 'detail': facts})
        elif case == 'immutable-leftover':
            # Clean refusal: no trial armed, slot a untouched, a truthful error naming the leftover.
            ok = (cb.get('trial') is None and cb.get('active') == 'a' and rec.get('outcome') == 'failed'
                  and bool(doc.get('last_error')))
            self.ev.step({'step': 'case-immutable-leftover-refused', 'verdict': 'pass' if ok else 'FAIL', 'detail': facts})

    def networks_gate(self):
        unit = 'lumenos-control-networks.socket'
        socket = show(unit)
        enabled = run(['systemctl', 'is-enabled', unit])
        user = pwd.getpwnam('lumenos-control')
        probe = run(['/usr/bin/python3', '-I', '-B', str(HERE / 'networks-probe.py')],
                    user=user.pw_uid, group=user.pw_gid, extra_groups=[])
        facts = json.loads(probe['out']) if probe['rc'] == 0 else {}
        ok = (socket.get('ActiveState') == 'active' and enabled.get('out', '').strip() == 'enabled'
              and enabled['rc'] == 0 and probe['rc'] == 0 and facts.get('uid') == user.pw_uid)
        self.ev.step({'step': 'networks-helper-after-upgrade', 'verdict': 'pass' if ok else 'FAIL',
                      'detail': {'socket': socket, 'enabled': enabled, 'probe': probe, 'facts': facts}})

    def run_trial(self):
        fx = self.fixture
        env = self.environment()
        self.privileged_tools_step()
        if fx.get('upgrade') and fx.get('case')=='policy-foreign':
            self.run_policy_foreign_trial(env);return
        st = self.status()
        osv = ((st.get('result') or {}).get('os') or {})
        doc = read_json('/lumenos/userdata/os-update/status.json') or {}
        if not st.get('ok'):  # owner status unavailable (TCG deadline): judge from the status document
            osv = {'state': doc.get('phase'), 'installed': doc.get('current'), 'source': 'status-file',
                   'progress': {'last_error': doc.get('last_error')}}
        boot = env['boot']
        cb = (boot.get('control_block') or {}).get('state') or {}
        ok = (boot.get('slot') == 'b' and cb.get('active') == 'b' and cb.get('trial') is None
              and osv.get('state') == 'committed' and osv.get('installed') == fx['developer_version'])
        self.ev.step({'step': 'trial-boot-committed', 'verdict': 'pass' if ok else 'FAIL',
                      'detail': {'slot': boot.get('slot'), 'control_block': boot.get('control_block'),
                                 'os_state': osv.get('state'), 'installed': osv.get('installed'),
                                 'admitted': osv.get('admitted'), 'reason': osv.get('reason'),
                                 'last_error': (osv.get('progress') or {}).get('last_error')},
                      'reply': st, 'boot_ok': self.unit_evidence('lumenos-boot-ok.service')})
        self.settings_step('settings-get-after-trial', 'settings')
        tree = run(['find', '/lumenos/userdata/slots', '-maxdepth', '2', '-printf', '%M %u:%g %s %p\n']).get('out')
        self.ev.step({'step': 'slots-after-trial', 'verdict': 'info', 'detail': tree})
        if fx.get('upgrade'):
            seed=read_json(str(RESULTS/'seed/previous-policy.json')) or {}
            snapshot,policy_ok=self.upgrade_policy('upgrade-next-policy-preserves-previous',(seed.get('target')or{}).get('sha256'))
            unit=show('lumenos-boot-ok.service')
            judged=self.upgrade_contract().judged(unit,cb,boot.get('slot'),'b')
            self.ev.step({'step':'upgrade-next-trial-actually-judged','verdict':'pass' if policy_ok and judged and st.get('ok') else 'FAIL',
                          'detail':{'policy':snapshot,'boot_ok':unit,'control':cb,'owner_status':st}})
        if not fx.get('upgrade'):self.upgrade_policy('fresh-policy-after-trial',fx['fresh_policy_sha256'])
        if ok:
            if (fx.get('upgrade') or {}).get('networks_seed'):
                self.networks_gate()
            self.replay_gate()
        else:
            self.ev.step({'step': 'replay-gate', 'verdict': 'SKIP', 'detail': 'trial boot did not commit'})

    def replay_gate(self):
        """Cross-slot developer replay floor, on slot b after boot-ok committed."""
        fx = self.fixture
        variants = fx.get('replay_variants') or {}
        carried = read_json(str(RESULTS / 'install' / 'floor-slot-a.json')) or {}
        slot_a = (carried.get('floor') or {})
        now_fact = file_fact(FLOORS)
        rows_a, rows_b = floor_rows(slot_a.get('text')), floor_rows(now_fact.get('text'))
        base = variants.get('base') or {}
        matches = [r for r in (rows_a or {}).values() if r.get('revision') == base.get('revision')
                   and r.get('sha256') == base.get('sha256') and r.get('version') == fx['developer_version']]
        ok = (bool(slot_a.get('exists')) and len(matches) == 1 and now_fact.get('sha256') == slot_a.get('sha256')
              and rows_b == rows_a)
        selftest = not carried
        self.ev.step({'step': 'replay-floor-carried-to-slot-b',
                      'verdict': 'SKIP' if selftest else ('pass' if ok else 'FAIL'),
                      'detail': {'note': 'trial-selftest: no install phase ran, nothing to carry' if selftest else None,
                                 'slot_a_boot': (carried.get('boot') or {}).get('boot_id'),
                                 'slot_a_slot': (carried.get('boot') or {}).get('slot'),
                                 'slot_a_floor': slot_a, 'slot_b_floor': now_fact,
                                 'expected_base': base, 'base_rows_on_slot_a': matches}})
        if selftest:
            # HARNESS SELF-TEST ONLY: establish developer settings and a floor on this slot through the
            # owner path, so the variant plumbing below is exercised.
            got = self.settings_step('replay-selftest-settings-get', 'settings')
            dev = (got.get('result') or {}).get('developer') or {}
            if not dev.get('enabled'):
                self.settings_step('replay-selftest-developer-save', 'settings-developer',
                                   {'expected_revision': dev.get('revision') or 0, 'enabled': True,
                                    'components': {'ui': None, 'os': fx['developer_endpoint']}})
            self.ev.step({'step': 'replay-selftest-select-base', 'verdict': 'info', 'detail': select_variant(fx, 'base')})
            self.job_step('replay-selftest-base-os-check-developer', 'os-check', 900, expect_outcome=('checked',))
            slot_a = file_fact(FLOORS)
        expect = {'lower': 'revision went backwards', 'equal-different': 'equal developer revision has different bytes'}
        for name in ('lower', 'equal-different'):
            if name not in variants:
                self.ev.step({'step': 'replay-%s-refused' % name, 'verdict': 'SKIP', 'detail': 'variant not served'})
                continue
            selected = select_variant(fx, name)
            before = file_fact(FLOORS)
            rec = self.job_step('replay-%s-os-check-developer' % name, 'os-check', 900, expect_outcome=('failed',))
            after = file_fact(FLOORS)
            st = self.status()
            osv = ((st.get('result') or {}).get('os') or {})
            text = ' '.join(str(x) for x in (rec.get('detail'), rec.get('last_error')) if x)
            ok = (rec.get('mode') == 'owner' and rec.get('outcome') == 'failed' and expect[name] in text
                  and bool(slot_a.get('exists')) and before.get('sha256') == after.get('sha256') == slot_a.get('sha256')
                  and st.get('ok') and not osv.get('has_update') and not osv.get('can_install')
                  and osv.get('available') in (None, fx['developer_version']))
            self.ev.step({'step': 'replay-%s-refused' % name, 'verdict': 'pass' if ok else 'FAIL',
                          'error': rec.get('detail'),
                          'detail': {'variant': variants[name], 'select': selected, 'expected_error': expect[name],
                                     'updater_error': rec.get('detail'), 'public_error': rec.get('last_error'),
                                     'job_outcome': rec.get('outcome'), 'floor_before': before.get('sha256'),
                                     'floor_after': after.get('sha256'), 'floor_slot_a': slot_a.get('sha256'),
                                     'offer': {k: osv.get(k) for k in ('state', 'installed', 'available',
                                                                       'has_update', 'can_install')}}})
        self.ev.step({'step': 'replay-restore-base-variant', 'verdict': 'info', 'detail': select_variant(fx, 'base')})


def main():
    words = dict(w.split('=', 1) for w in Path('/proc/cmdline').read_text().split() if '=' in w)
    phase, results = words.get('lumenos.qemutest'), words.get('lumenos.qemuresults')
    if not phase or not results:
        print('qemu-owner-test: no lumenos.qemutest/qemuresults on the command line; doing nothing')
        return 0
    dev = Path('/dev/disk/by-uuid') / results
    for _ in range(60):
        if dev.exists():
            break
        time.sleep(1)
    RESULTS.mkdir(parents=True, exist_ok=True)
    subprocess.run(['mount', '-o', 'sync', str(dev), str(RESULTS)], check=True)
    fixture = json.loads((HERE / 'fixture.json').read_text())
    driver = Driver(phase, fixture)
    try:
        getattr(driver, 'run_' + phase.replace('-', '_'))()
        driver.failed_units_check('failed-units-final-check')
        driver.ev.write('done.json', {'phase': phase, 'time': now(), 'boot_id': boot_facts()['boot_id']})
    except BaseException:  # noqa: BLE001
        driver.ev.write('driver-crash.json', {'traceback': traceback.format_exc()})
    finally:
        os.sync()
        subprocess.run(['umount', str(RESULTS)])
        if fixture.get('poweroff', True):
            subprocess.run(['systemctl', '--no-block', 'poweroff'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
