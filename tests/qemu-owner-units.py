#!/usr/bin/env python3
"""Boot a REAL LumenOS A/B slot image under qemu-system-aarch64 (systemd, real units) and drive the
owner-page update units through their actual sandbox, collecting runtime evidence.

    python3 -I tests/qemu-owner-units.py --image IMAGE_DIR --work WORK_DIR [--no-network]
        [--dev-image DIR] [--phase full|probe] [--port 8443]

IMAGE_DIR holds Image, initrd, root.img and slot.json (an image/ab/build-slot.py output or a
candidate's ab-slot/). WORK_DIR must be new or empty (~4 GB of sparse disk images).
See tests/qemu-owner-units/README.md for what is substituted and what each step proves.

Nothing here needs root, production keys or the physical Mirror. The guest-side driver
(tests/qemu-owner-units/guest/) talks only to the image's owner socket as lumenos-control.
"""
import argparse
import datetime
import hashlib
import http.server
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import ssl
import stat
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'tests/qemu-owner-units'
sys.path.insert(0, str(ROOT / 'tests'))
import test_ab_uboot_sandbox as U  # noqa: E402  (GPT layout shared with the other A/B QEMU tests)

SLOT_FILES = ('Image', 'imx8mm-mirror.dtb', 'initrd', 'root.img')
MKFS = '/usr/sbin/mkfs.ext4'
DEBUGFS = '/usr/sbin/debugfs'



def log(msg):
    print('[%s] %s' % (datetime.datetime.now().strftime('%H:%M:%S'), msg), flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


def need_tools():
    missing = [t for t in ('qemu-system-aarch64', 'fakeroot', 'unsquashfs', 'ssh-keygen', 'openssl')
               if shutil.which(t) is None] + [t for t in (MKFS, DEBUGFS) if not os.access(t, os.X_OK)]
    if missing:
        sys.exit('missing host tools: ' + ', '.join(missing))


# --- inputs -------------------------------------------------------------------------------
def copy_image(src, dest, fixture):
    """Copy and pin the slot files (hashes must equal slot.json)."""
    dest.mkdir(parents=True)
    slot = json.loads((src / 'slot.json').read_bytes())
    pins = {}
    for name in SLOT_FILES + ('slot.json',):
        if not (src / name).is_file():
            sys.exit('%s lacks %s' % (src, name))
        shutil.copyfile(src / name, dest / name)
        pins[name] = sha256(dest / name)
        if name in SLOT_FILES and pins[name] != slot['files'][name]['sha256']:
            sys.exit('%s does not match slot.json' % name)
    known = [label for label, ref in fixture['reference_images'].items()
             if all(pins.get(k) == v for k, v in ref.items())]
    return {'dir': str(src), 'sha256': pins, 'slot': slot, 'matches_reference': known}


def extract_image_files(root_img, dest):
    """The files the host needs from the image under test (never the repo's copies)."""
    want = ['etc/lumenos/update.conf', 'usr/local/sbin/lumenos-abctl', 'etc/passwd', 'etc/group', 'usr/share/lumenos/update/update-dispatch']
    subprocess.run(['unsquashfs', '-no-xattrs', '-q', '-n', '-d', str(dest), str(root_img), *want],
                   check=True, stdout=subprocess.DEVNULL)
    return {w: sha256(dest / w) for w in want}


def source_identity():
    def git(*a):
        r = subprocess.run(['git', '-C', str(ROOT), *a], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    # Every file that shapes a run, wherever it executes (host, guest or remote host).
    files = sorted([HERE / 'fixture.json', Path(__file__), ROOT/'tests/test_ab_uboot_sandbox.py',
                    ROOT/'services/lumenos-ab/lumenos-abctl', ROOT/'image/ab/make-boot-script.py']
                   + [p for d in ('guest', 'remote') for p in (HERE / d).iterdir() if p.is_file()])
    return {'head': git('rev-parse', 'HEAD'), 'dirty': bool(git('status', '--porcelain', '--', 'tests')),
            'harness_files': {str(p.relative_to(ROOT)): sha256(p) for p in files}}


# --- developer channel fixtures (throwaway keys only) --------------------------------------
def developer_slot(image, version):
    # The metadata and linked payload must come from the same next-image input.
    slot = dict(image['slot'])
    slot.update(version=version, tag='lumenos-os-' + version)
    return slot


def require_reviewed_previous(image,fixture):
    version=image['slot']['version'];baseline=fixture.get('upgrade_baselines',{}).get(version)
    if not isinstance(baseline,dict) or baseline.get('reference_label') not in image['matches_reference']:
        raise ValueError('previous release is unknown or does not match exact reviewed pins: '+version)
    return baseline


def artifact_relation(image,development):
    return {'original_next_version':image['slot']['version'],'original_next_tag':image['slot']['tag'],
            'original_next_slot_json_sha256':image['sha256']['slot.json'],
            'original_next_payloads':image['slot']['files'],
            'derived_developer_slot_json_sha256':development['slot_json_sha256'],
            'offered_fixture_version':development['channel']['version'],
            'offered_fixture_tag':development['channel']['tag'],
            'slot_metadata_fields_changed':['version','tag'],
            'payload_bytes_preserved':True,'stable_channel_install_qualified':False,
            'scope':'real root code and units through a locally signed developer fixture; not byte-identical published stable metadata'}


def validate_next_payloads(work,image):
    for name in SLOT_FILES:
        payload=work/'dev-image'/name
        pin=image['slot']['files'][name]
        if payload.stat().st_size!=pin['bytes'] or sha256(payload)!=pin['sha256']:
            raise ValueError('developer next-image pin mismatch: '+name)


def developer_fixtures(work, image, fixture, port):
    validate_next_payloads(work,image)
    keys, pki = work / 'keys', work / 'pki'
    keys.mkdir(mode=0o700)
    key = keys / 'dev-ed25519'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', '', '-f', str(key)], check=True)
    public = ' '.join(key.with_suffix('.pub').read_text().split()[:2])
    host = fixture['developer_host']
    subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/dev/serve-dev-channel.py'), 'init-pki',
                    '--dir', str(pki), '--host', host, '--days', '30'], check=True, stdout=subprocess.DEVNULL)
    ca_pem = (pki / 'ca.pem').read_text()
    der = ssl.PEM_cert_to_DER_cert(ca_pem)
    origin = 'https://%s:%d' % (host, port)
    version = fixture['developer_version']
    served = work / 'served'
    build = served / 'os/builds' / version
    build.mkdir(parents=True)
    slot = developer_slot(image, version)
    slot_bytes = (json.dumps(slot, indent=2, sort_keys=True) + '\n').encode()
    (build / 'slot.json').write_bytes(slot_bytes)
    for name in SLOT_FILES:
        payload=work/'dev-image'/name
        if payload.stat().st_size!=slot['files'][name]['bytes'] or sha256(payload)!=slot['files'][name]['sha256']:
            raise ValueError('developer next-image pin mismatch: '+name)
        os.link(payload, build / name)
    base = '%s/os/builds/%s/' % (origin, version)
    channel = {'schema': 1, 'channel': 'dev', 'component': 'os', 'version': version, 'layout': 'ab-1',
               'tag': slot['tag'], 'base_url': base,
               'slot': {'url': base + 'slot.json', 'bytes': len(slot_bytes),
                        'sha256': hashlib.sha256(slot_bytes).hexdigest()},
               'components': {'rootfs': version},
               'development': {'schema': 1, 'revision': fixture['developer_revision']},
               'notes': {'title': 'QEMU harness developer build', 'items': ['Throwaway-key test fixture.']}}
    signers = keys / 'allowed_signers'
    signers.write_text('lumenos-development namespaces="lumenos-os-update-dev" %s\n' % public)

    def publish(name, value):
        """Sign one channel variant into served/os/variants/<name>/ and prove it verifies for the
        role the Mirror will require (lumenos-development / lumenos-os-update-dev)."""
        folder = served / 'os/variants' / name
        folder.mkdir(parents=True)
        body = (json.dumps(value, indent=1, sort_keys=True) + '\n').encode()
        (folder / 'channel.json').write_bytes(body)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', 'lumenos-os-update-dev',
                        str(folder / 'channel.json')], check=True)
        with open(folder / 'channel.json', 'rb') as data:
            subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signers), '-I', 'lumenos-development', '-n',
                            'lumenos-os-update-dev', '-s', str(folder / 'channel.json.sig')], stdin=data,
                           check=True, stdout=subprocess.DEVNULL)
        return {'revision': value['development']['revision'], 'sha256': hashlib.sha256(body).hexdigest(),
                'signature_sha256': sha256(folder / 'channel.json.sig'), 'notes': value['notes']}

    variants = {'base': publish('base', channel)}
    for name, spec in fixture['replay_variants'].items():
        if name == 'comment':
            continue
        value = json.loads(json.dumps(channel))
        value['development']['revision'] = spec['revision']
        value['notes'] = {'title': channel['notes']['title'], 'items': [spec['notes_item']]}
        variants[name] = publish(name, value)
    # /os/channel.json(.sig) is served from variants/<current-variant> (remote/remote-run.py Served).
    (served / 'os/current-variant').write_text('base\n')
    raw = (served / 'os/variants/base/channel.json').read_bytes()
    endpoint = {'url': origin + '/os/channel.json', 'key': public,
                'ca': {'pem': ca_pem, 'sha256': hashlib.sha256(der).hexdigest()}}
    return endpoint, {'channel_sha256': hashlib.sha256(raw).hexdigest(), 'variants': variants,
                      'signature_sha256': variants['base']['signature_sha256'],
                      'slot_json_sha256': hashlib.sha256(slot_bytes).hexdigest(), 'channel': channel,
                      'developer_key': public, 'ca_sha256': endpoint['ca']['sha256']}


def serve(work, port):
    """Plain static HTTPS for the OS developer layout (serve-dev-channel.py serves only /ui/)."""
    Served = load_module('qemu_owner_units_remote_run', HERE / 'remote/remote-run.py').Served
    Served.log_path = str(work / 'https-server.log')
    handler = lambda *a, **kw: Served(*a, directory=str(work / 'served'), **kw)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', port), handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(work / 'pki/server.pem', work / 'pki/server.key')
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# --- guest disks -----------------------------------------------------------------------------
def selftest_slot_b(work, b, dev_meta):
    """HARNESS SELF-TEST ONLY (--phase trial-selftest): slot b as the updater would have staged it
    (developer slot files, slot.json, the signed channel and its signature), so the trial half of the
    harness (boot.scr emulation, trial boot, boot-ok commit, evidence) can be validated on an image
    whose owner install cannot arm a trial. Never an owner-unit result."""
    build = work / 'served/os/builds' / dev_meta['channel']['version']
    for name in SLOT_FILES + ('slot.json',):
        os.link(build / name, b / name)
    shutil.copyfile(work / 'served/os/variants/base/channel.json', b / 'channel.json')
    shutil.copyfile(work / 'served/os/variants/base/channel.json.sig', b / 'channel.json.sig')


def networks_seed():
    cfg = dict(bind='192.168.6.9', port=8443, origin='https://192.168.6.9:8443',
               networks=['192.168.6.0/24', '192.168.3.0/24'], state='/var/lib/lumenos-control',
               cert='/nonexistent/test-cert', key='/nonexistent/test-key',
               auth_socket='/run/lumenos-control-auth.sock', kiosk_socket='/run/lumenos-control/kiosk.sock')
    return (json.dumps(cfg, sort_keys=True, indent=2) + '\n').encode()


def build_tree(work, fixture, image_conf, endpoint, network, selftest=None, case='none', variants=None, fallback_image=None):
    tree = work / 'userdata-tree'
    for name in SLOT_FILES + ('slot.json',):
        (tree / 'slots/a').mkdir(parents=True, exist_ok=True)
        os.link(work / 'image' / name, tree / 'slots/a' / name)
    prev = fixture['slot_b_previous']
    b = tree / 'slots/b'
    b.mkdir(parents=True)
    old = dict(json.loads((work / 'image/slot.json').read_bytes()))
    files = {}
    if selftest:
        selftest_slot_b(work, b, selftest)
    elif fallback_image is not None:
        for name in SLOT_FILES+('slot.json',):os.link(fallback_image/name,b/name)
    else:
        for name in SLOT_FILES:
            data = ('old %s of %s\n' % (name, prev['old_version'])).encode() * 64
            (b / name).write_bytes(data)
            files[name] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        old.update(version=prev['old_version'], tag='lumenos-os-' + prev['old_version'], files=files)
        (b / 'slot.json').write_text(json.dumps(old, indent=2, sort_keys=True) + '\n')
    ownership = []
    for row in prev['entries']:
        path = b / row['path']
        path.parent.mkdir(parents=True, exist_ok=True)
        if row['type'] == 'dir':
            path.mkdir(exist_ok=True)
        elif row['type'] == 'file':
            path.write_text('previous slot b data\n')
        ownership.append(row)
    # Guest-side fixtures in the shared /etc overlay upper (recorded in fixture.json).
    etc = tree / 'data/etc/upper'
    (etc / 'lumenos').mkdir(parents=True)
    health = fixture['guest_fixtures']['health_override']
    conf = image_conf.rstrip('\n') + ('\n# --- QEMU harness guest-only override (tests/qemu-owner-units/fixture.json) ---\n'
                                      'OS_HEALTH_UNITS=%s\nOS_HEALTH_WAIT=%s\n'
                                      % (health['OS_HEALTH_UNITS'], health['OS_HEALTH_WAIT']))
    (etc / 'lumenos/update.conf').write_text(conf)
    drv = etc / 'lumenos-qemu-test'
    drv.mkdir()
    for source in (HERE/'guest').glob('*.py'):
        shutil.copyfile(source,drv/source.name)
    guest_fixture = {'case': case, 'developer_endpoint': endpoint, 'developer_version': fixture['developer_version'],
                     'automatic_os_install_hours': fixture['automatic_os_install_hours'], 'network': network,
                     'image_default_health_units': fixture['image_default_health_units'], 'poweroff': True,
                     'upgrade': fixture.get('upgrade'), 'fallback_image':fixture.get('fallback_image'), 'failed_unit_policy':fixture['failed_unit_policy'], 'fresh_policy_sha256':fixture.get('fresh_policy_sha256'),
                     'replay_variants': {k: {'revision': v['revision'], 'sha256': v['sha256']}
                                         for k, v in (variants or {}).items()}}
    (drv / 'fixture.json').write_text(json.dumps(guest_fixture, indent=1, sort_keys=True) + '\n')
    units = etc / 'systemd/system'
    (units / 'multi-user.target.wants').mkdir(parents=True)
    if (fixture.get('upgrade') or {}).get('networks_seed'):
        # Isolated supplemental run. No TLS keys and no real HTTPS listener in this fixture.
        for name in ('lumenos-control.timer', 'lumenos-control-bootstrap.timer'):
            (units / name).symlink_to('/dev/null')
        config = etc / 'lumenos/control.json'
        config.write_bytes(networks_seed())
        config.chmod(0o644)
        for directory in (etc, config.parent, drv, units.parent, units, units / 'multi-user.target.wants'):
            directory.chmod(0o755)
        for path in drv.iterdir():
            path.chmod(0o644)
    shutil.copyfile(HERE / 'guest/qemu-owner-test.service', units / 'qemu-owner-test.service')
    os.symlink('/etc/systemd/system/qemu-owner-test.service',
               units / 'multi-user.target.wants/qemu-owner-test.service')
    if case in ('policy-foreign','policy-foreign-committed'):
        source=HERE/'guest'/('qemu-policy-poison-committed.service' if case=='policy-foreign-committed' else 'qemu-policy-poison.service')
        shutil.copyfile(source,units/'qemu-policy-poison.service')
        wants=units/'sysinit.target.wants';wants.mkdir()
        (wants/'qemu-policy-poison.service').symlink_to('/etc/systemd/system/qemu-policy-poison.service')
    return tree, ownership, conf, guest_fixture


def fakeroot_mkfs(tree, image, size, uuid, label, ownership):
    """mkfs.ext4 -d inside fakeroot: everything root-owned except the listed entries. No root needed."""
    # Image-style modes: root-owned, never group/other-writable (the updaters refuse such files).
    script = ['set -e', 'chown -R 0:0 .', 'chmod -R go-w .']
    for row in ownership:
        p = 'slots/b/' + row['path']
        if row['type'] == 'whiteout':
            script.append('rm -f %s && mknod %s c 0 0' % (p, p))
        script.append('chown -h %d:%d %s' % (row['uid'], row['gid'], p))
        if 'mode' in row:
            script.append('chmod %s %s' % (row['mode'], p))
    script.append('truncate -s %d %s' % (size, image))
    script.append('%s -q -F -L %s -U %s -d . %s' % (MKFS, label, uuid, image))
    subprocess.run(['fakeroot', 'sh', '-c', '\n'.join(script)], cwd=tree, check=True)


IMMUTABLE_LEFTOVER = 'slots/b/var/upper/lib/mirror-cache/session.db'


def build_disks(work, fixture, A, tree, ownership, trial=False, case='none'):
    size = fixture['userdata_bytes']
    part = work / 'userdata.ext4'
    fakeroot_mkfs(tree, part, size - (1 << 20), fixture['userdata_uuid'], 'LUMENOS', ownership)
    if case == 'immutable-leftover':
        # NEGATIVE-CASE FIXTURE: EXT2_IMMUTABLE_FL (0x10) on one previously-booted slot b entry,
        # set unprivileged with debugfs on the image; even full root cannot unlink it in the guest.
        def flags():
            out = subprocess.run([DEBUGFS, '-R', 'stat /%s' % IMMUTABLE_LEFTOVER, str(part)],
                                 capture_output=True, text=True).stdout
            return int(out.split('Flags: ', 1)[1].split()[0], 16)
        want = flags() | 0x10
        subprocess.run([DEBUGFS, '-w', '-R', 'set_inode_field /%s flags 0x%x' % (IMMUTABLE_LEFTOVER, want), str(part)],
                       check=True, capture_output=True)
        if flags() != want:
            sys.exit('could not set the immutable flag on the leftover')
    with open(part, 'r+b') as f:
        f.truncate(size)
        lo, hi = fixture['initial_control']['seq']
        active = fixture['initial_control']['active'].encode()
        second = A.pack(active, b'b', 3, hi) if trial else A.pack(active, b'\0', 0, hi)
        for off, copy in zip(A.copy_offsets(size), (A.pack(active, b'\0', 0, lo), second)):
            f.seek(off)
            f.write(copy)
    disk = work / 'disk.img'
    U.DATA_SECTORS = size // 512
    empty = work / 'empty'
    empty.write_bytes(b'')
    U.gpt_disk(disk, empty)                      # GPT only; partition 9 is streamed in below
    with open(part, 'rb') as src, open(disk, 'r+b') as dst:
        dst.truncate((U.DATA_LBA + U.DATA_SECTORS + 64) * 512)
        dst.seek(U.DATA_LBA * 512)
        while True:
            chunk = src.read(16 << 20)
            if not chunk:
                break
            if chunk.count(0) == len(chunk):
                dst.seek(len(chunk), os.SEEK_CUR)    # keep it sparse
            else:
                dst.write(chunk)
    part.unlink()
    results = work / 'results.img'
    rtree = work / 'results-tree'
    rtree.mkdir()
    fakeroot_mkfs(rtree, results, 256 << 20, fixture['results_uuid'], 'QRESULTS', [])
    return disk, results, size


class LocalDisk:
    def __init__(self, path):
        self.path = path

    def read(self, offset, length):
        with open(self.path, 'rb') as f:
            f.seek(offset)
            return f.read(length)

    def write(self, offset, data):
        with open(self.path, 'r+b') as f:
            f.seek(offset)
            f.write(data)


class Remote:
    """A remote QEMU host over ssh (BatchMode). Everything lives under one run directory there."""
    ROOT = 'lumenos-qemu-harness'

    def __init__(self, spec, work):
        self.host, _, rel = spec.partition(':')
        rel = rel.strip('/') or self.ROOT
        if rel != self.ROOT and not rel.startswith(self.ROOT + '/'):
            sys.exit('--remote directory must be ~/%s or below it' % self.ROOT)
        self.dir = '%s/%s' % (rel, work.name)            # relative to the remote home

    def ssh(self, command, check=True, **kw):
        r = subprocess.run(['ssh', '-o', 'BatchMode=yes', self.host, command], capture_output=True, **kw)
        if check and r.returncode != 0:
            sys.exit('remote command failed (%s): %s' % (command[:120], r.stderr[-2000:]))
        return r

    def push(self, sources, dest=''):
        subprocess.run(['rsync', '-a', '-H', '--sparse', *[str(p) for p in sources],
                        '%s:%s/%s' % (self.host, self.dir, dest)], check=True)

    def pull(self, name, dest):
        subprocess.run(['rsync', '-a', '--sparse', '%s:%s/%s' % (self.host, self.dir, name), str(dest)], check=True)

    def facts(self):
        out = self.ssh('uname -a; sw_vers 2>/dev/null; sysctl -n hw.ncpu hw.memsize machdep.cpu.brand_string 2>/dev/null;'
                       ' /opt/homebrew/bin/qemu-system-aarch64 --version | head -1', text=True).stdout
        return {'host': self.host, 'dir': '~/' + self.dir, 'facts': out}


class RemoteDisk:
    """Sector I/O on the remote disk image via dd over ssh (only the control-block sectors move)."""
    def __init__(self, remote, name):
        self.remote, self.name = remote, name

    def read(self, offset, length):
        assert offset % 512 == 0 and length % 512 == 0
        r = self.remote.ssh('dd if=%s/%s bs=512 skip=%d count=%d 2>/dev/null'
                            % (self.remote.dir, self.name, offset // 512, length // 512))
        return r.stdout

    def write(self, offset, data):
        assert offset % 512 == 0 and len(data) % 512 == 0
        self.remote.ssh('dd of=%s/%s bs=512 seek=%d conv=notrunc 2>/dev/null'
                        % (self.remote.dir, self.name, offset // 512), input=data)
        if self.read(offset, len(data)) != data:
            sys.exit('remote control-block write did not read back')


def read_control(A, disk, size):
    copies = b''.join(disk.read(U.DATA_LBA * 512 + off, 512) for off in A.copy_offsets(size))
    index, state = A.choose(copies)
    return copies, {'copy': index, 'state': A.describe(state)}


def emulate_boot_script(A, disk, size):
    """What boot.scr does before loading a slot (abctl plan_boot is its model)."""
    copies, before = read_control(A, disk, size)
    slot, writes, fallback = A.plan_boot(copies)
    for index, sector in writes:
        disk.write(U.DATA_LBA * 512 + A.copy_offsets(size)[index], sector)
    _, after = read_control(A, disk, size)
    return slot.decode(), {'before': before, 'after_boot_script': after, 'slot': slot.decode(),
                           'fallback': fallback.decode() if fallback else None, 'writes': len(writes)}


def arm_old_trial(A, disk, size):
    copies,before=read_control(A,disk,size)
    if before['state']['active']!='b' or before['state']['trial'] is not None:
        raise ValueError('old-root compatibility trial requires a committed next slot')
    index,state=A.choose(copies);sequence=state['seq']+1
    if sequence>=2**32:raise ValueError('control sequence exhausted')
    disk.write(U.DATA_LBA*512+A.copy_offsets(size)[1-index],A.pack(b'b',b'a',3,sequence))
    _,after=read_control(A,disk,size)
    if after['state']['trial']!='a':raise ValueError('old trial readback differs')
    return {'before':before,'armed':after,'scope':'host administrative old-root compatibility trial, not owner downgrade or hardware rollback qualification'}


def qemu_argv(binary, accel, cpu, kernel, initrd, disk, results, fixture, slot, phase):
    append = ('console=ttyAMA0 panic=-1 lumenos.slot=%s lumenos.datauuid=%s lumenos.qemutest=%s '
              'lumenos.qemuresults=%s' % (slot, fixture['userdata_uuid'], phase, fixture['results_uuid']))
    # User networking: 10.0.2.2 is the host (developer HTTPS server). --no-network only SKIPs the
    # stable-channel steps in the guest; the private developer server stays reachable.
    net = ['-netdev', 'user,id=n0', '-device', 'virtio-net-device,netdev=n0']
    return [binary, '-M', 'virt', '-cpu', cpu, '-smp', '4', '-m', '2048', '-accel', accel,
            '-nographic', '-no-reboot', '-kernel', kernel, '-initrd', initrd,
            '-drive', 'file=%s,if=virtio,format=raw' % disk, '-drive', 'file=%s,if=virtio,format=raw' % results,
            *net, '-append', append]


def boot(work, image_dir, disk, results, fixture, slot, phase, timeout, network):
    log_path = work / ('serial-%s.log' % phase)
    argv = qemu_argv('qemu-system-aarch64', 'tcg,thread=multi,tb-size=1024',
                     os.environ.get('QEMU_OWNER_UNITS_CPU', 'cortex-a53'), str(image_dir / 'Image'),
                     str(image_dir / 'initrd'), disk, results, fixture, slot, phase)
    t0 = time.time()
    with open(log_path, 'w') as out:
        r = subprocess.run(['timeout', str(timeout), *argv], stdout=out, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL)
    version = subprocess.run(['qemu-system-aarch64', '--version'], capture_output=True, text=True).stdout.splitlines()[0]
    return {'argv': argv, 'exit': r.returncode, 'timed_out': r.returncode == 124, 'seconds': round(time.time() - t0),
            'serial_log': str(log_path), 'host': os.uname().nodename, 'accel': 'tcg', 'qemu_version': version}


def boot_remote(remote, work, image_name, fixture, slot, phase, timeout, port):
    """One boot on the remote host: HVF, dev channel served there; serial + results copied back."""
    argv = qemu_argv('/opt/homebrew/bin/qemu-system-aarch64', 'hvf', 'host', '%s/Image' % image_name,
                     '%s/initrd' % image_name, 'disk.img', 'results.img', fixture, slot, phase)
    command = ('cd %s && /opt/homebrew/bin/python3 -I remote-run.py --root served --cert pki/server.pem --key pki/server.key '
               '--port %d --timeout %d --serial serial-%s.log --request-log https-server.log -- %s'
               % (remote.dir, port, timeout, phase, ' '.join(shlex.quote(a) for a in argv)))
    r = remote.ssh(command, text=True)
    result = json.loads(r.stdout.strip().splitlines()[-1])
    remote.pull('serial-%s.log' % phase, work / ('serial-%s.log' % phase))
    remote.pull('results.img', work / 'results.img')
    remote.pull('https-server.log', work / 'https-server-remote.log') if remote.ssh(
        'test -f %s/https-server.log' % remote.dir, check=False).returncode == 0 else None
    result.update(argv=argv, accel='hvf', serial_log=str(work / ('serial-%s.log' % phase)))
    return result


def read_evidence(path,limit=8*1024*1024):
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or not 0<info.st_size<=limit:return None,'invalid file geometry'
            raw=os.read(fd,limit+1)
            if len(raw)!=info.st_size:return None,'short/changed evidence'
        finally:os.close(fd)
        def pairs(rows):
            result={}
            for key,value in rows:
                if key in result:raise ValueError('duplicate key')
                result[key]=value
            return result
        def constant(_):raise ValueError('nonfinite constant')
        return json.loads(raw,object_pairs_hook=pairs,parse_constant=constant),None
    except FileNotFoundError:return None,'missing'
    except (OSError,ValueError,UnicodeError):return None,'unreadable/invalid JSON'


def read_results(work, results, phase):
    dest = work / 'results'
    dest.mkdir(exist_ok=True)
    result=subprocess.run([DEBUGFS, '-R', 'rdump /%s %s' % (phase, dest), str(results)], capture_output=True)
    out=dest/phase;bundle={};errors={}
    for key,name,limit,optional in (('summary','summary.json',8*1024*1024,False),
                                   ('environment','environment.json',8*1024*1024,False),
                                   ('done','done.json',16384,True),
                                   ('install_marker','install-in-flight.json',256*1024,True)):
        value,error=read_evidence(out/name,limit);bundle[key]=value
        if error and not(optional and error=='missing'):errors[key]=error
    if result.returncode:errors['extract']='debugfs failed'
    bundle['evidence_errors']=errors
    return out,bundle.pop('summary'),bundle


def apply_qualification(report,contract,fixture,*,upgrade,phase,case):
    if upgrade:
        result=contract.qualify_upgrade(report['boots'],fixture['upgrade'],'committed' if case=='policy-foreign-committed' else case=='policy-foreign')
    elif phase=='full':result=contract.qualify_fresh(report['boots'],fixture['fresh_policy_sha256'])
    else:result=contract.qualify_diagnostic(report['boots'],phase)
    report['qualification']=result
    return 0 if result['pass'] else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--image', type=Path, required=True)
    ap.add_argument('--work', type=Path, required=True)
    ap.add_argument('--fallback-image',type=Path,help='real inactive old slot at initial upgrade state (required real071 for previous072)')
    ap.add_argument('--upgrade-from', type=Path, help='real previous release; --image is NEXT, preserve produced /etc over forward and old-root trial')
    ap.add_argument('--dev-image', type=Path, help='slot files offered by the developer channel (default: --image)')
    ap.add_argument('--no-network', action='store_true', help='SKIP the real stable-channel checks')
    ap.add_argument('--phase', choices=('full', 'probe', 'trial-selftest'), default='full',
                    help='probe: environment only; trial-selftest: harness self-test of the trial half '
                         '(slot b pre-staged host-side, trial armed host-side; not an owner-unit result)')
    ap.add_argument('--port', type=int, default=8443)
    ap.add_argument('--boot-timeout', type=int, default=1800)
    ap.add_argument('--install-timeout', type=int, default=5400)
    ap.add_argument('--case', choices=('none', 'refused-reboot', 'immutable-leftover', 'policy-foreign', 'policy-foreign-committed'), default='none',
                    help='negative case for the install phase (see README)')
    ap.add_argument('--remote', metavar='USER@HOST:DIR',
                    help='prepare disks here, boot under HVF on an arm64 macOS host (DIR under ~/lumenos-qemu-harness)')
    ap.add_argument('--networks-gate', action='store_true', help='supplemental upgrade with disposable allowed-networks fixture')
    args = ap.parse_args()
    if args.networks_gate and (not args.upgrade_from or args.case != 'none'):
        ap.error('--networks-gate requires --upgrade-from and case none')
    if args.upgrade_from and (args.dev_image or args.phase!='full' or args.case not in ('none','policy-foreign','policy-foreign-committed')):
        ap.error('--upgrade-from uses --image NEXT, full phases and case none, policy-foreign or policy-foreign-committed only')
    if args.fallback_image and not args.upgrade_from:ap.error('--fallback-image requires --upgrade-from')
    if args.case in ('policy-foreign','policy-foreign-committed') and not args.upgrade_from:ap.error('policy-foreign requires real --upgrade-from')
    need_tools()
    fixture = json.loads((HERE / 'fixture.json').read_text())
    work = args.work.resolve()
    if work.exists() and any(work.iterdir()):
        sys.exit('%s must be new or empty' % work)
    work.mkdir(parents=True, exist_ok=True)
    started = time.time()
    report = {'started': datetime.datetime.now().isoformat(), 'source': source_identity(), 'fixture': fixture,
              'network': not args.no_network}
    log('pinning image')
    boot_src=(args.upgrade_from or args.image).resolve()
    next_src=(args.image if args.upgrade_from else args.dev_image or args.image).resolve()
    report['image'] = copy_image(boot_src, work / 'image', fixture)
    report['dev_image'] = report['image'] if next_src == boot_src else copy_image(next_src, work / 'dev-image-copy', fixture)
    (work / 'dev-image').symlink_to(work / ('image' if next_src == boot_src else 'dev-image-copy'))
    upgrade_contract=load_module('host_upgrade_contract',HERE/'guest/upgrade-contract.py')
    base_core=upgrade_contract.core(report['image']['slot']['version'])
    if args.upgrade_from:
        previous_baseline=require_reviewed_previous(report['image'],fixture)
        next_core=upgrade_contract.core(report['dev_image']['slot']['version'])
        if next_core<=base_core or report['image']['sha256']['root.img']==report['dev_image']['sha256']['root.img']:
            sys.exit('upgrade requires distinct real roots and a newer NEXT version')
        fixture['developer_version']='%d.%d.%d-dev.20261229.1'%next_core
        fixture['upgrade']={'previous_version':report['image']['slot']['version'],'next_version':report['dev_image']['slot']['version'],
                            'previous_root_sha256':report['image']['sha256']['root.img'],'next_root_sha256':report['dev_image']['sha256']['root.img'],
                            'boundary':'real previous boot produces /etc; actual firstboot provisioning is unqualified in QEMU',
                            'seed_history':'clean previous-release /etc overlay plus declared fixtures, NOT live hand-repaired upgrade history',
                            'next_must_preserve_baseline_guard':True,'fresh_next_boot_covered':False,
                            'fresh_next_gate':'separate original --image NEXT full mode; upgrade mode does not qualify a fresh NEXT /etc',
                            'automatic_failed_trial_rollback_covered':False}
        if args.networks_gate:
            fixture['upgrade']['networks_seed'] = hashlib.sha256(networks_seed()).hexdigest()
            fixture['upgrade']['masked_timers'] = ['lumenos-control.timer', 'lumenos-control-bootstrap.timer']
        report['upgrade']=fixture['upgrade']
    else:
        fixture['developer_version'] = fixture['developer_version'].replace(
            '{next_patch}', '%d.%d.%d' % (base_core[0], base_core[1], base_core[2] + 1))
    fallback=None
    if args.upgrade_from and previous_baseline.get('required_fallback') and not args.fallback_image:
        sys.exit('reviewed previous baseline requires --fallback-image '+previous_baseline['required_fallback'])
    if args.fallback_image:
        fallback=work/'fallback-image'
        report['fallback_image']=copy_image(args.fallback_image.resolve(),fallback,fixture)
        fallback_baseline=require_reviewed_previous(report['fallback_image'],fixture)
        if previous_baseline.get('required_fallback') and report['fallback_image']['slot']['version']!=previous_baseline['required_fallback']:
            sys.exit('inactive fallback differs from reviewed baseline requirement')
        extract_image_files(fallback/'root.img',work/'fallback-root')
        actual=sha256(work/'fallback-root/usr/share/lumenos/update/update-dispatch')
        expected=fallback_baseline['dispatcher_sha256']
        if actual!=expected:sys.exit('fallback policy source differs from reviewed release')
        fixture['fallback_image']={'version':report['fallback_image']['slot']['version'],
                                  'root_sha256':report['fallback_image']['sha256']['root.img'],'dispatcher_sha256':actual,
                                  'cross_baseline_policy':'Known cross-baseline refusal, NOT executed or PASS; preserving the prior guard cannot retrofit a different strict old root.' if previous_baseline.get('required_fallback') else 'not qualified',
                                  'var_overlay':'synthetic multi-owner cleanup stress remains explicitly recorded'}
    report['image_files_used_on_host'] = extract_image_files(work / 'image/root.img', work / 'image-root')
    A = load_module('image_abctl', work / 'image-root/usr/local/sbin/lumenos-abctl')
    image_conf = (work / 'image-root/etc/lumenos/update.conf').read_text()
    fixture['fresh_policy_sha256']=sha256(work/'image-root/usr/share/lumenos/update/update-dispatch')
    if args.upgrade_from:
        actual=sha256(work/'image-root/usr/share/lumenos/update/update-dispatch')
        expected=previous_baseline['dispatcher_sha256']
        if actual!=expected:sys.exit('previous release policy source differs from pinned reviewed baseline')
        fixture['upgrade']['previous_dispatch_sha256']=actual
    log('developer fixtures (throwaway key + private CA)')
    endpoint, report['developer_channel'] = developer_fixtures(work, report['dev_image'], fixture, args.port)
    report['developer_channel']['artifact_relation']=artifact_relation(report['dev_image'],report['developer_channel'])
    server = None if args.remote else serve(work, args.port)
    log('building guest disks (fakeroot + mkfs.ext4 -d)')
    selftest = report['developer_channel'] if args.phase == 'trial-selftest' else None
    tree, ownership, conf, guest_fixture = build_tree(work, fixture, image_conf, endpoint, not args.no_network, selftest, args.case,
                                                      report['developer_channel']['variants'],fallback)
    report['guest_fixtures'] = {'update.conf': conf, 'driver_fixture': guest_fixture,
                                'slot_b_entries': ownership, **fixture['guest_fixtures']}
    disk, results, size = build_disks(work, fixture, A, tree, ownership, trial=bool(selftest), case=args.case)
    shutil.rmtree(tree)
    if args.remote:
        remote = Remote(args.remote, work)
        report['remote'] = remote.facts()
        report['remote']['design'] = ('disks/fixtures prepared on this host; disk.img, results.img, kernel/initrd, '
                                      'served dev channel and throwaway server cert rsynced to the remote run dir; '
                                      'QEMU -accel hvf -cpu host and the dev HTTPS server run there; boot.scr '
                                      'emulation and control-block reads stay here via dd over ssh; results.img '
                                      'and serial logs copied back after each boot')
        log('shipping work dir to %s:~/%s' % (remote.host, remote.dir))
        t0 = time.time()
        remote.ssh('mkdir -p %s/pki %s/image %s/dev-image' % ((remote.dir,) * 3))
        remote.push([disk, results, HERE / 'remote/remote-run.py'])
        remote.push([work / 'served'])
        remote.push([work / 'pki/server.pem', work / 'pki/server.key'], 'pki/')
        for name in ('image', 'dev-image'):
            remote.push([work / name / 'Image', work / name / 'initrd'], name + '/')
        report['remote']['ship_seconds'] = round(time.time() - t0)
        ddisk = RemoteDisk(remote, 'disk.img')
    else:
        ddisk = LocalDisk(disk)
    report['boots'] = []
    phases = (['seed','install','trial'] if args.case=='policy-foreign' else ['seed','install','trial','committed-foreign'] if args.case=='policy-foreign-committed' else ['seed','install','trial','rollback']) if args.upgrade_from else {'probe': ['probe'], 'trial-selftest': ['trial'], 'full': ['install', 'trial']}[args.phase]
    report['phase'] = 'real-upgrade' if args.upgrade_from else args.phase
    report['case'] = args.case
    for phase in phases:
        if phase=='rollback':
            try:report['old_root_trial']=arm_old_trial(A,ddisk,size)
            except ValueError as error:
                report['boots'].append({'phase':phase,'skipped':str(error),'verdict':'FAIL'});break
        slot, bootscr = emulate_boot_script(A, ddisk, size)
        if phase == 'trial' and bootscr['before']['state']['trial'] is None:
            report['boots'].append({'phase': phase, 'skipped': 'no trial armed after the install phase',
                                    'control': bootscr})
            log('trial boot skipped: no trial was armed')
            break
        log('boot %s: slot %s' % (phase, slot))
        timeout = args.install_timeout if phase == 'install' else args.boot_timeout
        if args.remote:
            run = boot_remote(remote, work, 'dev-image' if phase in ('trial','committed-foreign') else 'image', fixture, slot, phase,
                              timeout, args.port)
        else:
            run = boot(work, work / ('dev-image' if phase in ('trial','committed-foreign') else 'image'), disk, results, fixture, slot,
                       phase, timeout, not args.no_network)
        _, after = read_control(A, ddisk, size)
        out, summary, evidence = read_results(work, results, phase)
        entry = {'phase': phase, 'boot_script': bootscr, 'qemu': run, 'control_after_poweroff': after,
                 'results_dir': str(out), 'summary': summary,
                 'install_in_flight': os.path.lexists(out/'install-in-flight.json'),
                 'driver_done': os.path.lexists(out/'done.json'), 'driver_crash': os.path.lexists(out/'driver-crash.json'),**evidence}
        if args.upgrade_from:entry['qualification']=upgrade_contract.qualify_phase(entry,fixture['upgrade'],args.case=='policy-foreign')
        report['boots'].append(entry)
        log('boot %s finished in %ss (qemu exit %s); control after: %s' % (phase, run['seconds'], run['exit'], after))
        if args.upgrade_from and not entry['qualification']['pass']:
            log('upgrade stopped: phase evidence did not qualify: '+str(entry['qualification']['errors']));break
        for row in summary or []:
            log('  %-30s %-5s %s' % (row.get('step'), row.get('verdict'),
                                    json.dumps({k: row[k] for k in ('outcome', 'error', 'unit_result',
                                                                    'exec_main_status') if row.get(k)})))
    if server:
        server.shutdown()
    report['seconds'] = round(time.time() - started)
    (work / 'report.json').write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + '\n')
    log('report: %s (%ss)' % (work / 'report.json', report['seconds']))
    verdict=apply_qualification(report,upgrade_contract,fixture,upgrade=bool(args.upgrade_from),phase=args.phase,case=args.case)
    (work/'report.json').write_text(json.dumps(report,indent=1,sort_keys=True,default=str)+'\n')
    if verdict:sys.exit(verdict)


if __name__ == '__main__':
    main()
