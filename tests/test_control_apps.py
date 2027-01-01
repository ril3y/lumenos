"""Apps v1: package admission, media admission, the signed store index, grants, revoke,
the media registry, audit-before-action, the root helper's request shape and the owner routes.
Temp directories and throwaway ssh keys only; no network, no systemd, no device."""
import importlib.util
import asyncio
import hashlib
import io
import os
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import unittest

from aiohttp import ClientSession, UnixConnector, web
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
ASSETS = ROOT / 'services/lumenos-media/assets'
sys.path.insert(0, str(BASE))
import runtime as R  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


A = load('lumenos_apps_store', BASE / 'apps_store.py')
sys.modules['lumenos_apps_store'] = A
P = A.P
M = P.M
H = load('apps_helper_under_test', BASE / 'apps-helper.py')
WAV = (ASSETS / 'chime.wav').read_bytes()
MP4 = (ASSETS / 'demo-video.mp4').read_bytes()
POSTER = (ROOT / 'apps/boo/media/face.webp').read_bytes()
URL = 'https://github.com/ril3y/lumenos/releases/download/'
ADM = P.A


class WorkerProcess:
    """Connects the way systemd's Accept=yes does: a fresh apps_admission.py process per request, its stdin
    the connected SEQPACKET socket. So store tests cross the real process boundary and protocol."""
    def __init__(self):
        self.procs = []

    def connect(self):
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with child:
            self.procs.append(subprocess.Popen([sys.executable, '-I', str(BASE / 'apps_admission.py')], stdin=child,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE))
        parent.settimeout(60)
        return parent

    def close(self):
        for proc in self.procs:
            proc.wait(30)
            proc.stderr.close()


def keygen(folder, name):
    path = Path(folder) / name
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name, '-f', str(path)], check=True)
    return path, ' '.join(path.with_suffix('.pub').read_text().split()[:2])


def sign(key, data, namespace):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / 'data'
        src.write_bytes(data)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(key), '-n', namespace, str(src)], check=True, capture_output=True)
        return (Path(tmp) / 'data.sig').read_bytes()


def manifest(**over):
    m = {'schema': 2, 'id': 'boo', 'name': 'Boo', 'description': 'Jump scares.', 'version': '1.0.0', 'revision': 1,
         'publisher': {'id': 'lumenos', 'name': 'LumenOS'}, 'platform_api': {'app_api': [2, 2]}, 'privacy': 'high',
         'capabilities': ['display:card', 'display:stage', 'media:play', 'panel'], 'limits': {'stageMaxS': 15, 'volumeMax': 0.8},
         'media': {'bundled': [{'id': 'creak', 'kind': 'audio', 'file': 'media/creak.wav', 'title': 'Creaky door'},
                               {'id': 'face', 'kind': 'video', 'file': 'media/face.mp4', 'title': 'Face', 'poster': 'media/face.webp'}]},
         'panel': 'panel.json'}
    m.update(over)
    return m


def stage_manifest(sound='creak', **over):
    """A test app whose video names a companion sound: the pair the browser stage needs."""
    m = manifest(**over)
    m['media'] = {'bundled': [dict(row, sound=sound) if row['id'] == 'face' else dict(row) for row in m['media']['bundled']]}
    return m


def silence(seconds):
    """A strict PCM WAV of that length."""
    import wave
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100)
        w.writeframes(bytes(2 * int(44100 * seconds)))
    return out.getvalue()


PANEL = {'schema': 1, 'tabs': [{'id': 'scares', 'label': 'Scares', 'blocks': [{'type': 'now-playing'}, {'type': 'media-grid', 'media': ['creak', 'face']}]},
                               {'id': 'gallery', 'label': 'Gallery', 'blocks': [{'type': 'gallery'}]}]}


def tar(members, typeflags=None):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w', format=tarfile.USTAR_FORMAT) as t:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(data), 0, 0o644
            if typeflags and name in typeflags:
                info.type, info.size, info.linkname = typeflags[name], 0, 'app.json'
                t.addfile(info)
                continue
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def package(key, m=None, panel=PANEL, payload=None, namespace='lumenos-app', extra=(), drop=(), listing_over=None, typeflags=None):
    m = manifest() if m is None else m
    files = {'app.json': json.dumps(m).encode()}
    if panel is not None:
        files['panel.json'] = json.dumps(panel).encode()
    files.update(payload if payload is not None else {'media/creak.wav': WAV, 'media/face.mp4': MP4, 'media/face.webp': POSTER})
    listing = {'schema': 1, 'files': {n: {'bytes': len(d), 'sha256': P.sha256(d)} for n, d in files.items()}}
    if listing_over:
        listing_over(listing)
    raw = json.dumps(listing).encode()
    members = [(n, d) for n, d in sorted(files.items()) if n not in drop] + [('files.json', raw), ('files.json.sig', sign(key, raw, namespace))] + list(extra)
    return tar(members, typeflags)


def boo_package(key):
    """The real apps/boo sources, signed by a throwaway publisher key. Never a production key."""
    source = ROOT / 'apps/boo'
    m = json.loads((source / 'app.json').read_text())
    payload = {row[k]: (source / row[k]).read_bytes() for row in m['media']['bundled'] for k in ('file', 'poster') if k in row}
    return package(key, m=m, panel=json.loads((source / 'panel.json').read_text()), payload=payload)


class Keys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pub_key, cls.pub = keygen(cls.tmp.name, 'publisher')
        cls.other_key, cls.other = keygen(cls.tmp.name, 'other')
        cls.store_key, cls.store_pub = keygen(cls.tmp.name, 'store')
        cls.good = package(cls.pub_key)
        cls.staged = package(cls.pub_key, m=stage_manifest())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def refused(self, code, fn, *args, **kwargs):
        with self.assertRaises(P.PackageError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(str(caught.exception), code)


class Media(unittest.TestCase):
    def test_qualified_demo_video_is_admitted_and_stream_copied(self):
        seconds, frames, stream = M.check_mp4(MP4, 15)
        self.assertEqual((seconds, frames), (12.0, 720))
        self.assertTrue(stream.startswith(M.START))
        self.assertIn(M.START + bytes([0x67]), stream)  # avcC SPS precedes the first IDR

    def test_video_longer_than_the_stage_limit_is_refused(self):
        with self.assertRaisesRegex(M.MediaError, 'video_too_long'):
            M.check_mp4(MP4, 10)

    def test_non_qualified_level_in_avcc_is_refused(self):
        at = MP4.index(b'avcC') + 4
        bad = MP4[:at + 3] + bytes([40]) + MP4[at + 4:]
        with self.assertRaisesRegex(M.MediaError, 'video_avcc'):
            M.check_mp4(bad, 15)

    def test_fragmented_or_extra_boxes_are_refused(self):
        with self.assertRaisesRegex(M.MediaError, 'mp4_box_refused:moof'):
            M.check_mp4(MP4 + (16).to_bytes(4, 'big') + b'moof' + bytes(8), 15)

    def test_samples_may_not_share_or_overlap_bytes(self):
        at = MP4.index(b'stco') + 4
        count = int.from_bytes(MP4[at + 4:at + 8], 'big')
        self.assertGreater(count, 1)
        first = MP4[at + 8:at + 12]
        aliased = MP4[:at + 12] + first * (count - 1) + MP4[at + 8 + 4 * count:]
        with self.assertRaisesRegex(M.MediaError, 'mp4_sample_overlap'):
            M.check_mp4(aliased, 15)

    def test_composition_timeline_must_be_the_60_fps_grid(self):
        at = MP4.index(b'ctts') + 4 + 8  # version/flags, entry count, then the first (count, offset)
        second = at + 8 + 4
        bad = MP4[:second] + (100000000).to_bytes(4, 'big') + MP4[second + 4:]
        with self.assertRaisesRegex(M.MediaError, 'video_ctts_offset|video_timeline'):
            M.check_mp4(bad, 15)

    def test_coded_geometry_and_dpb_are_exact(self):
        M.check_sps(sps())
        for bad, code in ((sps(mbs_w=1048576), 'video_coded_size'), (sps(mbs_h=121), 'video_coded_size'),
                          (sps(crop=(0, 4, 0, 1)), 'video_crop'), (sps(refs=5), 'video_dpb_exceeds_level')):
            with self.assertRaisesRegex(M.MediaError, code):
                M.check_sps(bad)

    def test_wav_rules(self):
        self.assertAlmostEqual(M.wav_seconds(WAV), 1.089, places=2)
        for bad in (WAV[:40], b'RIFX' + WAV[4:], WAV[:20] + (24).to_bytes(2, 'little') + WAV[22:], WAV + b'\0\0'):
            with self.assertRaises(M.MediaError):
                M.wav_seconds(bad)

    def test_poster_is_checked_by_magic_only(self):
        self.assertEqual(M.check_poster(POSTER), 'image/webp')
        for bad in (b'<svg onload=alert(1)>' + bytes(20), b'RIFF' + (40).to_bytes(4, 'little') + b'WEBP' + bytes(36)):
            with self.assertRaises(M.MediaError):
                M.check_poster(bad)

    def test_audio_ceiling_scales_samples(self):
        scaled = M.scaled_wav(WAV, 0.5)
        self.assertEqual(len(scaled), len(WAV))
        import array
        a, b = array.array('h', WAV[44:]), array.array('h', scaled[44:])
        self.assertLessEqual(max(map(abs, b)), max(map(abs, a)) * 0.5 + 1)


class Package(Keys):
    def test_good_package_is_admitted(self):
        pkg = P.admit(self.good, self.pub, 'lumenos')
        self.assertEqual(set(pkg['media']), {'creak', 'face'})
        self.assertEqual(pkg['media']['face']['poster_type'], 'image/webp')
        self.assertEqual(pkg['panel'], PANEL)

    def test_a_video_may_name_a_bundled_sound_no_longer_than_itself(self):
        pkg = P.admit(self.staged, self.pub, 'lumenos')
        self.assertEqual(pkg['media']['face']['sound'], 'creak')
        self.assertNotIn('sound', pkg['media']['creak'])
        # A manifest without the key is admitted exactly as before: no sound on any item.
        self.assertFalse([i for i in P.admit(self.good, self.pub, 'lumenos')['media'].values() if 'sound' in i])
        rows = manifest()['media']['bundled']
        bad = [stage_manifest(sound='face'), stage_manifest(sound='missing'), stage_manifest(sound=['creak']), stage_manifest(sound=None),
               stage_manifest(sound='media/creak.wav'),
               manifest(media={'bundled': [dict(rows[0], sound='creak'), rows[1]]}),                  # only a video has a sound
               manifest(media={'bundled': [rows[0], dict(rows[1], sound='creak', overlay='x')]})]     # other keys stay refused
        for m in bad:
            self.refused('app_media_invalid', P.admit, package(self.pub_key, m=m), self.pub, 'lumenos')
        self.refused('app_media_invalid', P.admit, package(self.pub_key, m=manifest(media={'bundled': [rows[0], dict(rows[1], loop=True)]})),
                     self.pub, 'lumenos')
        # Measured, not declared: a sound that outlasts its picture (12 s) is refused.
        files = {'media/creak.wav': silence(12.5), 'media/face.mp4': MP4, 'media/face.webp': POSTER}
        self.refused('app_media_refused:face:sound_too_long', P.admit, package(self.pub_key, m=stage_manifest(), payload=files), self.pub, 'lumenos')
        P.admit(package(self.pub_key, m=stage_manifest(), payload=dict(files, **{'media/creak.wav': silence(12)})), self.pub, 'lumenos')

    def test_signature_rules(self):
        self.refused('signature_invalid', P.admit, self.good, self.other, 'lumenos')
        self.refused('signature_invalid', P.admit, package(self.pub_key, namespace='lumenos-store'), self.pub, 'lumenos')
        self.refused('signature_invalid', P.admit, package(self.other_key), self.pub, 'lumenos')

    def test_member_set_is_exact(self):
        self.refused('package_member_set', P.admit, package(self.pub_key, extra=[('media/extra.wav', WAV)]), self.pub, 'lumenos')
        self.refused('package_member_set', P.admit, package(self.pub_key, drop=('media/creak.wav',)), self.pub, 'lumenos')
        self.refused('package_member_duplicate', P.admit, package(self.pub_key, extra=[('app.json', b'{}')]), self.pub, 'lumenos')
        self.refused('package_member_name', P.admit, package(self.pub_key, extra=[('../evil', b'x')]), self.pub, 'lumenos')
        self.refused('package_member_name', P.admit, package(self.pub_key, extra=[('Media/X', b'x')]), self.pub, 'lumenos')
        self.refused('package_member_not_file', P.admit, package(self.pub_key, extra=[('media/link', b'')], typeflags={'media/link': tarfile.SYMTYPE}), self.pub, 'lumenos')

    def test_listed_digest_must_match(self):
        def tamper(listing):
            listing['files']['media/creak.wav']['sha256'] = '0' * 64
        self.refused('package_file_digest', P.admit, package(self.pub_key, listing_over=tamper), self.pub, 'lumenos')

    def test_manifest_rules(self):
        cases = [('app_capability_unavailable', manifest(capabilities=['camera:record', 'panel'])),
                 ('app_capability_unknown', manifest(capabilities=['root', 'panel'])),
                 ('app_exception_invalid', dict(manifest(), exceptions=['record-without-indicator'])),
                 ('app_exception_invalid', dict(manifest(), exceptions=['sound-without-card', 'sound-without-card'])),
                 ('app_exception_invalid', dict(manifest(capabilities=['display:card', 'media:play', 'panel']), exceptions=['stage-without-card'])),
                 ('app_exception_invalid', dict(manifest(), exceptions='stage-without-card')),
                 ('app_exception_invalid', dict(manifest(), exceptions=[[]])),
                 ('app_exception_invalid', dict(manifest(), exceptions=[{}])),
                 ('app_limits_invalid', manifest(limits={'stageMaxS': 15, 'volumeMax': 0.8, 'clipsMax': 20})),
                 ('app_api_unsupported', manifest(platform_api={'app_api': [1, 2]})),
                 ('package_publisher_mismatch', manifest(publisher={'id': 'someone', 'name': 'X'}))]
        for code, m in cases:
            self.refused(code, P.admit, package(self.pub_key, m=m), self.pub, 'lumenos')

    def test_limits_are_clamped_to_platform_ceilings(self):
        pkg = P.admit(package(self.pub_key, m=manifest(limits={'stageMaxS': 600, 'volumeMax': 1})), self.pub, 'lumenos')
        self.assertEqual(pkg['manifest']['limits'], {'stageMaxS': 15, 'volumeMax': 0.8})
        self.refused('app_limits_invalid', P.admit, package(self.pub_key, m=manifest(limits={'stageMaxS': 15})), self.pub, 'lumenos')

    def test_media_longer_than_granted_stage_is_refused(self):
        self.refused('app_media_refused:face:video_too_long', P.admit, package(self.pub_key, m=manifest(limits={'stageMaxS': 5, 'volumeMax': 0.8})), self.pub, 'lumenos')

    def test_panel_rules(self):
        bad = [('app_panel_block_unknown', [{'type': 'iframe'}]), ('app_panel_block_unavailable', [{'type': 'preview'}]),
               ('app_panel_invalid', [{'type': 'media-grid', 'media': ['other-apps-clip']}]),
               ('app_panel_invalid', [{'type': 'gallery', 'url': 'https://x'}])]
        for code, blocks in bad:
            panel = {'schema': 1, 'tabs': [{'id': 'a', 'label': 'A', 'blocks': blocks}]}
            self.refused(code, P.admit, package(self.pub_key, panel=panel), self.pub, 'lumenos')

    def test_index_pins_digest_declaration_and_identity(self):
        entry = index_entry(self.good)
        P.admit(self.good, self.pub, 'lumenos', expect=entry)
        self.refused('package_digest_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, sha256='1' * 64))
        self.refused('package_declaration_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, declaration_sha256='1' * 64))
        self.refused('package_index_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, revision=2))
        self.refused('package_index_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, capabilities=['display:card', 'media:play', 'panel']))
        self.refused('package_index_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, limits={'stageMaxS': 5, 'volumeMax': 0.8}))
        self.refused('package_index_mismatch', P.admit, self.good, self.pub, 'lumenos', expect=dict(entry, exceptions=['sound-without-card']))
        exc = package(self.pub_key, m=dict(manifest(), exceptions=['stage-without-card', 'sound-without-card']))
        entry = index_entry(exc)
        P.admit(exc, self.pub, 'lumenos', expect=entry)
        self.refused('package_index_mismatch', P.admit, exc, self.pub, 'lumenos', expect={k: v for k, v in entry.items() if k != 'exceptions'})
        self.refused('package_index_mismatch', P.admit, exc, self.pub, 'lumenos', expect=dict(entry, exceptions=['stage-without-card']))


def index_entry(blob, **over):
    members = P.read_tar(blob)
    m = json.loads(members['app.json'])
    row = {'id': m['id'], 'version': m['version'], 'revision': m['revision'], 'publisher': m['publisher']['id'],
           'url': URL + 'app-%s-%s/%s-%s.lmapp' % (m['id'], m['version'], m['id'], m['version']), 'bytes': len(blob),
           'sha256': P.sha256(blob), 'declaration_sha256': P.sha256(members['app.json']), 'title': m['name'],
           'summary': m['description'], 'capabilities': m['capabilities'], 'limits': m.get('limits', {})}
    if m.get('exceptions'):
        row['exceptions'] = m['exceptions']
    row.update(over)
    return row


class Media_:
    """A fake lumenos-media: one run at a time, request-id + instance fenced stop and renew, and
    for app assets a deadline, a lease and the sha256 of the exact registry file it would play."""
    def __init__(self, registry=None):
        self.calls, self.request, self.asset, self.stuck, self.instance = [], None, None, False, 'mgr-1'
        self.registry, self.lost_start_reply = registry, False

    def fenced(self, request):
        return (request.get('expect_instance') in (None, self.instance)
                and request.get('expect_request_id') in (None, self.request))

    def __call__(self, request):
        self.calls.append(request)
        if request['op'] == 'status':
            return {'ok': True, 'state': 'playing' if self.request else 'idle', 'asset': self.asset, 'request_id': self.request, 'instance': self.instance}
        if request['op'] == 'stop':
            if self.request is not None and not self.fenced(request):
                return {'ok': False, 'error': 'not current: another request owns the output'}
            if not self.stuck:
                self.request = self.asset = None
            return {'ok': True}
        if request['op'] == 'renew':
            if self.request is None or not self.fenced(request) or None in (request.get('expect_request_id'), request.get('expect_instance')):
                return {'ok': False, 'error': 'not current: that run is not playing'}
            return {'ok': True, 'renewed': True}
        if self.request:
            return {'ok': False, 'error': 'another playback owns the output; stop it first'}
        assert request['asset_id'].startswith('app_') and 1 <= request['deadline_s'] <= 17 and request['lease_s'] == A.LEASE_S, request
        if self.registry is not None:
            entry = json.loads(self.registry.read_text())['assets'][request['asset_id']]
            if hashlib.sha256(Path(entry['audio']).read_bytes()).hexdigest() != request['sha256']:
                return {'ok': False, 'error': 'app clip does not match its admitted sha256'}
        self.request, self.asset = request['request_id'], request['asset_id']
        if self.lost_start_reply:
            raise P.PackageError('media_unavailable')
        return {'ok': True, 'instance': self.instance}


class StoreCase(Keys):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name) / 'apps'
        self.signers = Path(self.dir.name) / 'allowed_signers'
        self.signers.write_text('lumenos-store namespaces="lumenos-store" %s\n' % self.store_pub)
        self.remote, self.media = {}, Media_(registry=self.root / 'media.json')
        self.publish(self.good, revision=1)
        self.now = [100.0]
        self.worker = WorkerProcess()
        self.addCleanup(self.worker.close)
        self.store = A.Store(root=self.root, signers=self.signers, fetcher=self.fetch, media=self.media, actions=Path(self.dir.name) / 'actions',
                             admission=ADM.SocketAdmission(connect=self.worker.connect),
                             monotonic=lambda: self.now[0], sleep=lambda s: self.now.__setitem__(0, self.now[0] + s), boot_id=lambda: 'boot-1')

    def tearDown(self):
        self.dir.cleanup()

    def fetch(self, url, limit):
        data = self.remote[url]
        if len(data) > limit:
            raise P.PackageError('store_download_too_large')
        return data

    def publish(self, blob, revision, key=None, publishers=None, **over):
        entry = index_entry(blob, **over)
        idx = {'schema': 1, 'store': 'lumenos', 'revision': revision, 'publishers': publishers or {'lumenos': self.pub}, 'apps': [entry]}
        raw = json.dumps(idx, sort_keys=True).encode()
        self.remote.update({A.INDEX_URL + 'index.json': raw, A.INDEX_URL + 'index.json.sig': sign(key or self.store_key, raw, 'lumenos-store'),
                            entry['url']: blob})
        return raw


SESSION = {'session': 'a' * 64, 'epoch': 'epoch'}


def sps(mbs_w=68, mbs_h=120, crop=(0, 4, 0, 0), refs=4):
    """A High@4.2 SPS in the qualified profile, with chosen geometry, crop and DPB size."""
    bits = []
    u = lambda v, n: bits.extend((v >> (n - 1 - i)) & 1 for i in range(n))
    def ue(v):
        v += 1
        n = v.bit_length()
        bits.extend([0] * (n - 1)); u(v, n)
    u(100, 8); u(0, 8); u(42, 8); ue(0); ue(1); ue(0); ue(0); u(0, 1); u(0, 1)
    ue(4); ue(0); ue(4)  # frame_num, poc type 0, poc lsb
    ue(refs); u(0, 1); ue(mbs_w - 1); ue(mbs_h - 1); u(1, 1); u(1, 1)
    u(1, 1); [ue(c) for c in crop]
    u(1, 1); u(1, 1); u(1, 8); u(0, 1)                    # vui, sar 1:1, no overscan
    u(1, 1); u(5, 3); u(0, 1); u(1, 1); u(6, 8); u(6, 8); u(6, 8); u(0, 1)
    u(1, 1); u(1, 32); u(120, 32); u(0, 1)               # timing 60/1, fixed_frame_rate 0
    u(0, 1); u(0, 1); u(0, 1)                            # no NAL/VCL HRD, no pic_struct
    u(1, 1); u(1, 1); ue(0); ue(0); ue(11); ue(11); ue(2); ue(max(refs, 4))  # bitstream restriction (x264's)
    u(1, 1)                                              # rbsp stop bit
    while len(bits) % 8:
        bits.append(0)
    body = bytes(int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))
    out, zeros = bytearray(), 0
    for byte in body:  # emulation prevention
        if zeros >= 2 and byte <= 3:
            out.append(3); zeros = 0
        out.append(byte); zeros = zeros + 1 if byte == 0 else 0
    return bytes([0x67]) + bytes(out)


def _locked_probe(root):
    import fcntl
    with open(Path(root) / '.lock', 'a+') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
    os._exit(0)


class Store(StoreCase):
    def play(self, media, surface, session=SESSION):
        prepared = self.store.prepare('boo', {'media': media, 'surface': surface}, session)
        return prepared, self.store.commit('boo', prepared['token'], session)

    def installed(self):
        self.store.refresh()
        app = self.store.install('boo')
        self.assertEqual(app['status'], 'pending_consent')
        return app

    def exceptional(self):
        blob = package(self.pub_key, m=dict(manifest(), exceptions=['stage-without-card', 'sound-without-card']))
        self.publish(blob, revision=2)
        return self.installed()

    def test_consent_grants_tier3_items_only_when_approved(self):
        app = self.exceptional()
        row = self.store.status()['installs'][0]
        self.assertEqual(row['consent_items'], ['display:stage', 'stage-without-card', 'sound-without-card'])
        self.assertEqual(row['consent_wording'], P.CONSENT_WORDING)
        self.assertIsNone(row['granted'])
        self.store.consent('boo', app['grant_revision'], ['sound-without-card'], P.CONSENT_WORDING)
        grant = self.store.state()['installs']['boo']['grant']
        self.assertEqual(grant['capabilities'], ['display:card', 'media:play', 'panel'])
        self.assertEqual((grant['exceptions'], grant['wording']), (['sound-without-card'], P.CONSENT_WORDING))
        self.assertEqual(self.store.status()['installs'][0]['granted']['exceptions'], ['sound-without-card'])

    def test_exception_requires_current_wording_and_is_rechecked_at_commit(self):
        app = self.exceptional()
        self.store.consent('boo', app['grant_revision'], ['sound-without-card'], P.CONSENT_WORDING)
        args = {'media': 'creak', 'surface': 'audio'}
        action = self.store.prepare('boo', args, SESSION)
        self.assertEqual(action['exception'], 'sound-without-card')
        state = self.store.state()
        state['installs']['boo']['grant']['wording'] = 1
        self.store.save(state)
        self.refused('app_action_expired', self.store.commit, 'boo', action['token'], SESSION)
        self.assertNotIn('exception', self.store.prepare('boo', args, SESSION))
        self.assertEqual(self.store.status()['installs'][0]['granted']['exceptions'], [])
        self.refused('app_args_invalid', self.store.prepare, 'boo', dict(args, without_card=True), SESSION)

    def test_consent_is_dependency_closed_and_exact(self):
        app = self.exceptional()
        self.refused('app_consent_dependency', self.store.consent, 'boo', app['grant_revision'], ['stage-without-card'], P.CONSENT_WORDING)
        self.refused('app_consent_invalid', self.store.consent, 'boo', app['grant_revision'], ['camera:record'], P.CONSENT_WORDING)
        self.refused('app_consent_invalid', self.store.consent, 'boo', app['grant_revision'], ['display:stage', 'display:stage'], P.CONSENT_WORDING)
        self.refused('app_consent_invalid', self.store.consent, 'boo', app['grant_revision'], 'display:stage', P.CONSENT_WORDING)
        self.refused('app_consent_invalid', self.store.consent, 'boo', app['grant_revision'], [[]], P.CONSENT_WORDING)
        self.refused('app_consent_invalid', self.store.consent, 'boo', app['grant_revision'], [{}], P.CONSENT_WORDING)
        # Sensitive approvals are bound to the wording version the page rendered.
        self.refused('app_consent_wording', self.store.consent, 'boo', app['grant_revision'], ['display:stage'])
        self.refused('app_consent_wording', self.store.consent, 'boo', app['grant_revision'], ['display:stage'], P.CONSENT_WORDING + 1)
        self.refused('app_consent_wording', self.store.consent, 'boo', app['grant_revision'], ['display:stage'], str(P.CONSENT_WORDING))
        self.assertEqual(self.store.state()['installs']['boo']['status'], 'pending_consent', 'a refused consent grants nothing')
        self.store.consent('boo', app['grant_revision'], ['display:stage', 'stage-without-card'], P.CONSENT_WORDING)
        grant = self.store.state()['installs']['boo']['grant']
        self.assertIn('display:stage', grant['capabilities']);self.assertEqual(grant['exceptions'], ['stage-without-card'])

    def test_an_update_never_inherits_an_approval(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        blob = package(self.pub_key, m=dict(manifest(version='1.0.1', revision=2), exceptions=['sound-without-card']))
        self.publish(blob, revision=2)
        self.store.refresh()
        updated = self.store.install('boo')
        self.assertEqual(updated['status'], 'pending_consent')
        self.assertIsNone(updated['grant'])
        self.assertEqual(self.store.status()['installs'][0]['consent_items'], ['display:stage', 'sound-without-card'])

    def test_refresh_needs_the_store_key_and_namespace(self):
        self.publish(self.good, 1, key=self.other_key)
        self.refused('store_signature_invalid', self.store.refresh)
        raw = self.publish(self.good, 1)
        self.remote[A.INDEX_URL + 'index.json.sig'] = sign(self.store_key, raw, 'lumenos-app')
        self.refused('store_signature_invalid', self.store.refresh)

    def test_index_exceptions_are_checked_before_use(self):
        for bad in ([[]], [{}], ['nope'], ['sound-without-card', 'sound-without-card'], 'sound-without-card'):
            self.publish(self.good, 1, exceptions=bad)
            self.refused('store_index_invalid', self.store.refresh)

    def test_index_cannot_roll_back_or_change_under_the_same_revision(self):
        self.publish(self.good, 5)
        self.store.refresh()
        self.publish(self.good, 4)
        self.refused('store_index_rollback', self.store.refresh)
        self.publish(self.good, 5, publishers={'lumenos': self.pub, 'extra': self.other})
        self.refused('store_index_conflict', self.store.refresh)
        self.publish(self.good, 6)
        self.assertEqual(self.store.refresh()['revision'], 6)

    def test_publisher_key_comes_from_the_signed_index(self):
        self.publish(self.good, 1, publishers={'lumenos': self.other})
        self.store.refresh()
        self.refused('signature_invalid', self.store.install, 'boo')

    def test_nothing_plays_before_consent_and_consent_must_be_current(self):
        app = self.installed()
        self.assertEqual(json.loads((self.root / 'media.json').read_text() if (self.root / 'media.json').exists() else '{"assets":{}}')['assets'], {})
        self.refused('app_not_granted', self.play, 'creak', 'audio')
        self.refused('app_grant_stale', self.store.consent, 'boo', app['grant_revision'] + 1)
        self.store.consent('boo', app['grant_revision'])
        assets = json.loads((self.root / 'media.json').read_text())['assets']
        self.assertEqual(set(assets), {'app_boo_creak', 'app_boo_face'})
        base = self.root / 'installed/boo' / P.sha256(self.good)
        self.assertEqual(assets['app_boo_face'], {'gc520': str(base / 'stream/face.h264'), 'fallback': str(base / 'media/face.mp4')})
        self.assertEqual(assets['app_boo_creak'], {'audio': str(base / 'stream/creak.wav')})
        self.assertEqual((base / 'stream/creak.wav').read_bytes(), M.scaled_wav(WAV, 0.8))
        self.assertEqual((base / 'stream/face.h264').read_bytes(), M.check_mp4(MP4, 15)[2])

    def test_play_stop_and_revoke(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        # display:stage is tier 3: a plain consent does not grant it.
        self.refused('app_grant_missing', self.store.prepare, 'boo', {'media': 'face', 'surface': 'stage'}, SESSION)
        self.store.revoke('boo')
        self.store.consent('boo', self.store.state()['installs']['boo']['grant_revision'], ['display:stage'], P.CONSENT_WORDING)
        self.refused('app_stage_unavailable', self.store.prepare, 'boo', {'media': 'face', 'surface': 'stage'}, SESSION)
        prepared, started = self.play('creak', 'audio')
        seconds = M.wav_seconds(WAV)
        self.assertEqual(prepared['surface'], 'audio')
        self.assertEqual(self.media.asset, 'app_boo_creak')
        start = [c for c in self.media.calls if c['op'] == 'start'][0]
        self.assertEqual((start['request_id'], start['deadline_s']), (started['request_id'], min(17, seconds + 1)))
        self.assertEqual(self.store.status()['installs'][0]['playing']['media'], 'creak')
        self.refused('media_busy', self.play, 'creak', 'audio')
        self.store.revoke('boo')
        self.assertIsNone(self.media.asset)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'stop'][-1], {'op': 'stop', 'expect_request_id': started['request_id'], 'expect_instance': 'mgr-1'})
        self.assertEqual(json.loads((self.root / 'media.json').read_text())['assets'], {})
        self.refused('app_not_granted', self.play, 'creak', 'audio')

    def test_stop_never_touches_another_run(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.play('creak', 'audio')
        self.media.request, self.media.asset = 'someone-else', 'chime'
        self.store.stop('boo')
        self.assertEqual(self.media.request, 'someone-else')
        self.assertFalse(any(c.get('op') == 'stop' for c in self.media.calls))

    def test_unretired_run_keeps_revoke_honest_and_files_on_uninstall(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.play('creak', 'audio')
        self.media.stuck = True
        self.refused('app_stop_unconfirmed', self.store.revoke, 'boo')
        self.assertEqual(self.store.state()['installs']['boo']['status'], 'revoked')
        self.assertEqual(json.loads((self.root / 'media.json').read_text())['assets'], {})
        self.refused('app_stop_unconfirmed', self.store.uninstall, 'boo')
        self.assertTrue((self.root / 'installed/boo').exists())

    def stage_granted(self):
        self.publish(self.staged, revision=1)
        app = self.installed()
        self.store.consent('boo', app['grant_revision'], ['display:stage'], P.CONSENT_WORDING)

    def test_stage_starts_the_videos_sound_with_its_digest_and_a_bounded_deadline(self):
        self.publish(self.staged, revision=1)
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.refused('app_grant_missing', self.store.prepare, 'boo', {'media': 'face', 'surface': 'stage'}, SESSION)
        self.store.revoke('boo')
        self.store.consent('boo', self.store.state()['installs']['boo']['grant_revision'], ['display:stage'], P.CONSENT_WORDING)
        media = {m['id']: m for m in self.store.status()['installs'][0]['media']}
        self.assertEqual((media['face']['stage'], media['creak']['stage']), (True, False))
        prepared, started = self.play('face', 'stage')
        self.assertEqual((prepared['surface'], prepared['media'], prepared['seconds'], prepared['ttl_s']), ('stage', 'face', 12.0, 14))
        self.assertEqual(prepared['stage'], {'clip_sha256': P.sha256(MP4), 'poster_sha256': P.sha256(POSTER)})
        starts = [c for c in self.media.calls if c['op'] == 'start']
        self.assertEqual(starts, [{'op': 'start', 'request_id': started['request_id'], 'asset_id': 'app_boo_creak', 'deadline_s': 13.0,
                                   'lease_s': A.LEASE_S, 'sha256': hashlib.sha256(M.scaled_wav(WAV, 0.8)).hexdigest()}])
        # The registry never gained a browser-stage asset: the video entry is the native one, untouched.
        self.assertEqual(set(json.loads((self.root / 'media.json').read_text())['assets']), {'app_boo_creak', 'app_boo_face'})
        self.assertEqual(self.store.status()['installs'][0]['playing'], {'media': 'face', 'surface': 'stage', 'title': 'Face'})
        self.refused('media_busy', self.play, 'creak', 'audio')
        self.store.stop('boo')
        self.assertIsNone(self.media.request)
        self.assertNotIn('stage', self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION))

    def test_the_boo_package_plays_its_face_full_screen_with_the_sting_at_half_gain(self):
        source = ROOT / 'apps/boo/media'
        self.publish(boo_package(self.pub_key), revision=3)
        app = self.installed()
        self.assertEqual((app['version'], app['exceptions']), ('1.2.0', ['stage-without-card', 'sound-without-card']))
        self.assertEqual(self.store.status()['installs'][0]['consent_items'], ['display:stage', *app['exceptions']])
        self.store.consent('boo', app['grant_revision'], ['display:stage'], P.CONSENT_WORDING)
        row = self.store.status()['installs'][0]
        self.assertEqual(row['granted'], {'capabilities': ['display:card', 'display:stage', 'media:play', 'panel'], 'exceptions': []})
        self.assertEqual(row['limits'], {'stageMaxS': 15, 'volumeMax': 0.5})
        # The owner page gets every row; the panel's grid names four of them, so the sting is no tile.
        self.assertEqual(sorted((m['id'], m['kind'], m['seconds'], m['stage']) for m in row['media']),
                         [('creak', 'audio', 3.0, False), ('face', 'video', 6.0, True), ('sting', 'audio', 5.9, False),
                          ('thunder', 'audio', 5.0, False), ('whisper', 'audio', 4.0, False)])
        self.assertEqual([b['media'] for t in row['panel']['tabs'] for b in t['blocks'] if b['type'] == 'media-grid'],
                         [['creak', 'whisper', 'thunder', 'face']])
        assets = json.loads((self.root / 'media.json').read_text())['assets']
        self.assertEqual(set(assets), {'app_boo_creak', 'app_boo_whisper', 'app_boo_thunder', 'app_boo_sting', 'app_boo_face'})
        for name in ('creak', 'whisper', 'thunder', 'sting'):
            self.assertEqual(Path(assets['app_boo_' + name]['audio']).read_bytes(),
                             M.scaled_wav((source / (name + '.wav')).read_bytes(), 0.5), name)
        prepared, started = self.play('face', 'stage')
        self.assertEqual((prepared['surface'], prepared['media'], prepared['seconds']), ('stage', 'face', 6.0))
        self.assertEqual(prepared['stage'], {'clip_sha256': P.sha256((source / 'face.mp4').read_bytes()),
                                             'poster_sha256': P.sha256((source / 'face.webp').read_bytes())})
        starts = [c for c in self.media.calls if c['op'] == 'start']
        self.assertEqual(starts, [{'op': 'start', 'request_id': started['request_id'], 'asset_id': 'app_boo_sting', 'deadline_s': 7.0,
                                   'lease_s': A.LEASE_S, 'sha256': P.sha256(M.scaled_wav((source / 'sting.wav').read_bytes(), 0.5))}])
        self.assertEqual(self.store.status()['installs'][0]['playing'], {'media': 'face', 'surface': 'stage', 'title': 'Face in the glass'})
        self.store.stop('boo')
        self.assertIsNone(self.media.request)
        # A sound by itself still plays with the card, and never as a stage.
        prepared, started = self.play('creak', 'audio')
        self.assertNotIn('stage', prepared)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'][-1]['asset_id'], 'app_boo_creak')
        self.store.stop('boo')
        self.refused('app_surface_invalid', self.store.prepare, 'boo', {'media': 'sting', 'surface': 'stage'}, SESSION)

    def test_stage_deadline_never_exceeds_the_platform_bound(self):
        self.stage_granted()
        state = self.store.state()
        state['installs']['boo']['media']['face']['seconds'] = 400.0   # even if a stored length were wrong
        self.store.save(state)
        self.play('face', 'stage')
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'][0]['deadline_s'], 17)

    def test_a_stage_token_is_single_use_and_bound_to_both_digests(self):
        self.stage_granted()
        args = {'media': 'face', 'surface': 'stage'}
        prepared = self.store.prepare('boo', args, SESSION)
        self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], {'session': 'b' * 64, 'epoch': 'epoch'})
        self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)  # consumed
        prepared = self.store.prepare('boo', args, SESSION)
        self.now[0] += A.PREPARE_TTL_S + 1
        self.refused('app_action_expired', self.store.commit, 'boo', prepared['token'], SESSION)
        for key, value in (('clip', lambda item: item['sha256'].__setitem__('clip', '0' * 64)),
                           ('sound', lambda item: None)):
            prepared = self.store.prepare('boo', args, SESSION)
            good, state = self.store.state(), self.store.state()
            value(state['installs']['boo']['media']['face'])
            if key == 'sound':
                state['installs']['boo']['media']['creak']['stream_sha256'] = '0' * 64
            self.store.save(state)
            self.refused('app_action_expired', self.store.commit, 'boo', prepared['token'], SESSION)
            self.store.save(good)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])
        _, started = self.play('creak', 'audio')   # a reused stage token never reaches a later run
        self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)
        self.assertEqual(self.media.request, started['request_id'])

    def test_stop_ends_every_play_prepared_before_it(self):
        self.stage_granted()
        for args in ({'media': 'face', 'surface': 'stage'}, {'media': 'creak', 'surface': 'audio'}):
            # Stop between prepare and commit: the record is gone.
            prepared = self.store.prepare('boo', args, SESSION)
            self.store.stop('boo')
            self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)
            # Even a record that survived (it could not be removed) is behind the app's fence.
            prepared = self.store.prepare('boo', args, SESSION)
            record = (self.store.actions / prepared['token']).read_bytes()
            self.store.stop('boo')
            self.assertFalse((self.store.actions / prepared['token']).exists())
            (self.store.actions / prepared['token']).write_bytes(record)
            self.refused('app_action_expired', self.store.commit, 'boo', prepared['token'], SESSION)
            # The fence holds when the state cannot be saved at Stop: the record is still removed.
            prepared = self.store.prepare('boo', args, SESSION)
            save, self.store.save = self.store.save, lambda state: (_ for _ in ()).throw(OSError('disk full'))
            try:
                self.store.stop('boo')
            finally:
                self.store.save = save
            self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)
            self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])
            # A custody watcher's stop of one named, ended run is not the owner's Stop: a newer prepared play goes on.
            prepared = self.store.prepare('boo', args, SESSION)
            self.assertEqual(self.store.stop('boo', {'request_id': 'app-' + '0' * 32, 'instance': 'mgr-1'})['stopped'], False)
            started = self.store.commit('boo', prepared['token'], SESSION)
            self.assertEqual(self.media.request, started['request_id'])
            # A commit that got in first is stopped by its request id.
            self.store.stop('boo')
            self.assertIsNone(self.media.request)
            self.assertEqual([c for c in self.media.calls if c['op'] == 'stop'][-1]['expect_request_id'], started['request_id'])
            self.media.calls.clear()
        # Stop removes only this app's prepared records.
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        other = self.store.actions / ('f' * 32)
        other.write_text(json.dumps({'token': 'f' * 32, 'app': 'other', 'boot': 'boot-1', 'expires': self.now[0] + 5}))
        self.store.stop('boo')
        self.assertEqual(sorted(p.name for p in self.store.actions.iterdir()), ['f' * 32])
        # Turning the app off and removing it move the fence too (their grant and install changes already void the records).
        fence = self.store.state()['installs']['boo']['action_fence']
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.store.revoke('boo')
        self.assertEqual(self.store.state()['installs']['boo']['action_fence'], fence + 1)
        self.store.consent('boo', self.store.state()['installs']['boo']['grant_revision'], ['display:stage'], P.CONSENT_WORDING)
        self.refused('app_action_expired', self.store.commit, 'boo', prepared['token'], SESSION)
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.store.uninstall('boo')
        self.refused('app_not_installed', self.store.commit, 'boo', prepared['token'], SESSION)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])

    def test_turning_off_or_removing_with_an_unwritable_state_still_ends_prepared_plays(self):
        self.stage_granted()
        for reduce in (self.store.revoke, self.store.uninstall):
            for args in ({'media': 'face', 'surface': 'stage'}, {'media': 'creak', 'surface': 'audio'}):
                prepared = self.store.prepare('boo', args, SESSION)
                before = (self.root / 'state.json').read_bytes()
                save, self.store.save = self.store.save, lambda state: (_ for _ in ()).throw(OSError('disk full'))
                try:
                    self.refused('apps_state_unwritable', reduce, 'boo')
                finally:
                    self.store.save = save
                # Nothing reached the disk: the app is still granted there, with the same grant revision and fence.
                self.assertEqual((self.root / 'state.json').read_bytes(), before)
                self.assertEqual(self.store.state()['installs']['boo']['status'], 'granted')
                self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])

    def failing(self, save=False, unlink=False, listing=False):
        """Patches for the IO a Stop uses to end prepared plays: the state save, record removal, the folder listing."""
        from contextlib import ExitStack
        from unittest import mock
        stack = ExitStack()
        if save:
            stack.enter_context(mock.patch.object(self.store, 'save', side_effect=OSError('state write failure')))
        if unlink:
            stack.enter_context(mock.patch.object(Path, 'unlink', side_effect=OSError('action removal failure')))
        if listing:
            stack.enter_context(mock.patch.object(Path, 'iterdir', side_effect=OSError('action listing failure')))
        return stack

    def test_stop_is_not_reported_done_unless_prepared_plays_are_proven_ended(self):
        self.stage_granted()
        args = {'media': 'creak', 'surface': 'audio'}
        for fault in ({'unlink': True}, {'listing': True}):
            # A run is playing and another play is prepared; the save and the record removal both fail.
            _, started = self.play('creak', 'audio')
            prepared = self.store.prepare('boo', args, SESSION)
            with self.failing(save=True, **fault):
                self.refused('app_stop_unconfirmed', self.store.stop, 'boo')
            # Retirement was still attempted, and done: the run is gone.
            self.assertEqual([c for c in self.media.calls if c['op'] == 'stop'][-1]['expect_request_id'], started['request_id'], fault)
            self.assertIsNone(self.media.request, fault)
            self.assertTrue((self.store.actions / prepared['token']).exists(), fault)
            # IO is back. A second Stop is confirmed, and the old token is refused.
            self.assertEqual(self.store.stop('boo')['stopped'], True, fault)
            self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)
            self.assertEqual(len([c for c in self.media.calls if c['op'] == 'start']), 1, fault)
            self.media.calls.clear()
        # One mechanism is enough, either one: Stop is confirmed and the old token is refused.
        for fault, code in (({'save': True}, 'app_action_invalid'), ({'unlink': True}, 'app_action_expired'), ({'listing': True}, 'app_action_expired')):
            prepared = self.store.prepare('boo', args, SESSION)
            with self.failing(**fault):
                self.assertEqual(self.store.stop('boo')['stopped'], True, fault)
            self.refused(code, self.store.commit, 'boo', prepared['token'], SESSION)
        # With nothing prepared at all, a failed save alone does not hold a Stop up; other apps' records are not this app's.
        (self.store.actions / ('f' * 32)).write_text(json.dumps({'token': 'f' * 32, 'app': 'other', 'boot': 'boot-1', 'expires': self.now[0] + 5}))
        with self.failing(save=True, unlink=True):
            self.assertEqual(self.store.stop('boo')['stopped'], True)
        # A record that cannot be read cannot be shown to be another app's: unremoved, the stop is unconfirmed.
        prepared = self.store.prepare('boo', args, SESSION)
        from unittest import mock
        with self.failing(save=True, unlink=True), mock.patch.object(Path, 'read_bytes', side_effect=OSError('read failure')):
            self.refused('app_stop_unconfirmed', self.store.stop, 'boo')
        self.store.stop('boo')
        self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)
        # A custody watcher's stop of its own run never depends on any of this.
        _, started = self.play('creak', 'audio')
        with self.failing(save=True, unlink=True):
            self.assertEqual(self.store.stop('boo', {'request_id': started['request_id'], 'instance': 'mgr-1'})['stopped'], True)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start' and c['request_id'] != started['request_id']], [])

    def test_an_unconfirmed_stop_never_claims_success_even_if_the_old_token_is_used_at_once(self):
        self.stage_granted()
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        with self.failing(save=True, unlink=True):
            self.refused('app_stop_unconfirmed', self.store.stop, 'boo')
        # No Stop has been reported done, so this start is not "after a completed Stop"; the next Stop ends it.
        started = self.store.commit('boo', prepared['token'], SESSION)
        self.assertEqual(self.store.stop('boo')['stopped'], True)
        self.assertIsNone(self.media.request)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'stop'][-1]['expect_request_id'], started['request_id'])

    def test_a_changed_sound_file_is_refused_at_stage_commit(self):
        self.stage_granted()
        prepared = self.store.prepare('boo', {'media': 'face', 'surface': 'stage'}, SESSION)
        next((self.root / 'installed/boo').glob('*/stream/creak.wav')).write_bytes(WAV)
        self.refused('media_unavailable', self.store.commit, 'boo', prepared['token'], SESSION)
        self.assertIsNone(self.media.request)
        self.assertIsNone(self.store.status()['installs'][0]['playing'])

    def test_a_video_whose_sound_is_gone_cannot_be_staged(self):
        self.stage_granted()
        state = self.store.state()
        state['installs']['boo']['media']['face']['sound'] = 'face'   # not an audio item
        self.store.save(state)
        self.refused('app_stage_unavailable', self.store.prepare, 'boo', {'media': 'face', 'surface': 'stage'}, SESSION)
        self.refused('app_surface_invalid', self.store.prepare, 'boo', {'media': 'creak', 'surface': 'stage'}, SESSION)

    def test_prepared_actions_are_single_use_and_bound(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], {'session': 'b' * 64, 'epoch': 'epoch'})
        self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)  # consumed
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.now[0] += A.PREPARE_TTL_S + 1
        self.refused('app_action_expired', self.store.commit, 'boo', prepared['token'], SESSION)
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.store.boot_id = lambda: 'boot-2'
        self.refused('app_action_expired', self.store.commit, 'boo', prepared['token'], SESSION)
        self.store.boot_id = lambda: 'boot-1'
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.store.revoke('boo')
        self.store.consent('boo', self.store.state()['installs']['boo']['grant_revision'])
        self.refused('app_action_expired', self.store.commit, 'boo', prepared['token'], SESSION)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])

    def test_a_failed_save_after_start_retires_that_run(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        real_save, calls = self.store.save, []
        def flaky(state):
            calls.append(1)
            if len(calls) == 2:  # the save that records the started run
                raise OSError('disk full')
            return real_save(state)
        self.store.save = flaky
        self.refused('apps_state_unwritable', self.store.commit, 'boo', prepared['token'], SESSION)
        self.store.save = real_save
        self.assertIsNone(self.media.request, 'the started run was stopped, fenced to its own id')
        stop = [c for c in self.media.calls if c['op'] == 'stop'][-1]
        self.assertEqual(stop['expect_request_id'], 'app-' + prepared['token'])

    def test_a_lost_start_reply_is_still_found_by_stop(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.media.lost_start_reply = True
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.refused('media_unavailable', self.store.commit, 'boo', prepared['token'], SESSION)
        self.assertIsNotNone(self.media.request)  # it did start
        self.assertTrue(self.store.stop('boo')['stopped'])
        self.assertIsNone(self.media.request)

    def test_a_refused_second_start_keeps_the_first_run_tracked(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.play('creak', 'audio')
        self.refused('media_busy', self.play, 'creak', 'audio')
        self.store.stop('boo')
        self.assertIsNone(self.media.request)

    def test_changed_playback_bytes_are_refused_at_commit(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        stream = next((self.root / 'installed/boo').glob('*/stream/creak.wav'))
        stream.write_bytes(WAV)  # the unscaled original: above the volume ceiling
        self.refused('media_unavailable', self.store.commit, 'boo', prepared['token'], SESSION)
        start = [c for c in self.media.calls if c['op'] == 'start'][-1]
        self.assertEqual(start['sha256'], hashlib.sha256(M.scaled_wav(WAV, 0.8)).hexdigest())
        self.assertIsNone(self.media.request)

    def test_stop_and_renew_name_one_run(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        _, a = self.play('creak', 'audio')
        run_a = {'request_id': a['request_id'], 'instance': a['instance']}
        self.assertEqual(self.store.renew('boo', run_a), {'renewed': True})
        self.store.stop('boo')
        _, b = self.play('creak', 'audio')
        self.assertEqual(self.store.stop('boo', run_a), {'app': 'boo', 'stopped': False, 'not_current': True})
        self.refused('app_run_gone', self.store.renew, 'boo', run_a)
        self.assertEqual(self.media.request, b['request_id'], 'the old run id never touches the new run')

    def test_a_stop_for_an_ended_run_never_reaches_a_pending_one(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        _, a = self.play('creak', 'audio')
        run_a = {'request_id': a['request_id'], 'instance': a['instance']}
        self.media.request = self.media.asset = None  # A ended on its own
        self.media.lost_start_reply = True             # B starts, but its reply is lost
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.refused('media_unavailable', self.store.commit, 'boo', prepared['token'], SESSION)
        b = self.media.request
        self.assertEqual(self.store.stop('boo', run_a), {'app': 'boo', 'stopped': False, 'not_current': True})
        self.assertEqual(self.media.request, b)

    def test_the_storage_budget_is_rechecked_at_publication(self):
        self.store.refresh()
        fetched = self.store.install_fetch('boo')
        old = A.INSTALLED_MAX
        A.INSTALLED_MAX = 1  # another install published meanwhile
        try:
            with self.store.locked(True):
                self.refused('apps_storage_full', self.store.install_commit, 'boo', fetched)
        finally:
            A.INSTALLED_MAX = old
        self.assertEqual(self.store.state()['installs'], {})

    def test_publication_counts_the_exact_bytes_it_writes(self):
        self.store.refresh()
        fetched = self.store.install_fetch('boo')
        pkg = fetched['pkg']
        exact = sum(map(len, pkg['files'].values())) + sum(len(i['stream']) for i in pkg['media'].values())
        old = A.INSTALLED_MAX
        try:
            A.INSTALLED_MAX = exact - 1
            with self.store.locked(True):
                self.refused('apps_storage_full', self.store.install_commit, 'boo', fetched)
            A.INSTALLED_MAX = exact
            with self.store.locked(True):
                self.store.install_commit('boo', fetched)
        finally:
            A.INSTALLED_MAX = old
        written = sum(f.stat().st_size for f in (self.root / 'installed').rglob('*') if f.is_file())
        self.assertEqual(written, exact)

    def test_cached_index_must_match_the_saved_floor(self):
        self.store.refresh()
        (self.root / 'index.json').write_bytes(b'{"schema":1}')  # a crash left a mismatched cache
        self.refused('store_not_checked', self.store.install, 'boo')

    def test_state_size_is_bounded(self):
        self.store.refresh()
        (self.root / 'state.json').write_bytes(b' ' * (A.STATE_MAX + 1))
        self.refused('apps_state_invalid', self.store.state)
        self.refused('apps_state_too_large', self.store.save, {'schema': 1, 'installs': {}, 'pad': 'x' * A.STATE_MAX})

    def test_expired_prepared_actions_are_pruned_and_bounded(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        for _ in range(A.ACTIONS_MAX):
            self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.refused('app_action_busy', self.store.prepare, 'boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.now[0] += A.PREPARE_TTL_S + 1
        self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.assertEqual(len(list((Path(self.dir.name) / 'actions').iterdir())), 1)

    def test_a_restarted_manager_is_not_the_same_run(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        _, started = self.play('creak', 'audio')
        self.media.instance = 'mgr-2'  # manager restarted; same request id would be a different run
        self.assertIsNone(self.store.status()['installs'][0].get('playing'))
        self.store.stop('boo')
        self.assertFalse(any(c['op'] == 'stop' for c in self.media.calls))

    def test_unproven_retirement_refuses_further_starts(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.play('creak', 'audio')
        self.media.stuck = True
        self.refused('app_stop_unconfirmed', self.store.stop, 'boo')
        prepared = None
        try:
            prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)
        except A.PackageError:
            pass
        if prepared:
            self.refused('media_unretired', self.store.commit, 'boo', prepared['token'], SESSION)
        self.media.stuck = False
        self.media.request = self.media.asset = None
        self.play('creak', 'audio')

    def test_publisher_change_is_refused(self):
        self.installed()
        other = package(self.pub_key, m=manifest(publisher={'id': 'someone', 'name': 'Someone'}))
        self.publish(other, 2, publishers={'lumenos': self.pub, 'someone': self.pub}, publisher='someone')
        self.store.refresh()
        self.refused('app_publisher_changed', self.store.install, 'boo')

    def test_two_helper_processes_never_lower_the_floor(self):
        import multiprocessing
        self.publish(self.good, 7)
        self.store.refresh()
        ctx = multiprocessing.get_context('fork')
        with self.store.locked(True):
            # While one helper holds the lock, another's refresh must wait, not interleave.
            proc = ctx.Process(target=_locked_probe, args=(str(self.root),))
            proc.start()
            proc.join(1.0)
            self.assertTrue(proc.is_alive())
        proc.join(10)
        self.assertEqual(proc.exitcode, 0)

    def test_consent_never_carries_over_to_a_reinstall(self):
        app = self.installed()
        old_revision = app['grant_revision']
        self.store.uninstall('boo')
        again = self.store.install('boo')
        self.assertNotEqual(again['grant_revision'], old_revision)
        self.refused('app_grant_stale', self.store.consent, 'boo', old_revision)

    def test_args_are_closed_and_scoped_to_the_app(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        for args, code in (({'media': 'app_other_clip', 'surface': 'audio'}, 'app_media_unknown'),
                           ({'media': 'face', 'surface': 'audio'}, 'app_surface_invalid'),
                           ({'media': 'creak', 'surface': 'audio', 'path': '/etc/shadow'}, 'app_args_invalid')):
            self.refused(code, self.store.prepare, 'boo', args, SESSION)
        self.refused('app_not_installed', self.store.prepare, 'other', {'media': 'creak', 'surface': 'audio'}, SESSION)
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])

    def test_stage_needs_display_stage(self):
        blob = package(self.pub_key, m=manifest(capabilities=['display:card', 'media:play', 'panel'], limits={'volumeMax': 0.8}))
        self.publish(blob, 1)
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.refused('app_capability_missing', self.store.prepare, 'boo', {'media': 'face', 'surface': 'stage'}, SESSION)

    def test_action_is_refused_when_audit_cannot_be_written(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        (self.root / 'audit.jsonl').unlink()
        (self.root / 'audit.jsonl').mkdir()
        self.refused('audit_unavailable', self.play, 'creak', 'audio')
        self.assertEqual([c for c in self.media.calls if c['op'] == 'start'], [])

    def test_broken_audit_never_blocks_stop_revoke_or_uninstall(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        self.play('creak', 'audio')
        (self.root / 'audit.jsonl').unlink()
        (self.root / 'audit.jsonl').mkdir()
        self.assertTrue(self.store.stop('boo')['audit_failed'])
        self.assertIsNone(self.media.request)
        self.media.request = None
        self.assertEqual(self.store.revoke('boo')['status'], 'revoked')
        self.assertTrue(self.store.uninstall('boo')['removed'])

    def test_update_needs_new_consent_and_uninstall_removes_files(self):
        app = self.installed()
        self.store.consent('boo', app['grant_revision'])
        blob = package(self.pub_key, m=manifest(version='1.0.1', revision=2))
        self.publish(blob, 2)
        self.store.refresh()
        updated = self.store.install('boo')
        self.assertEqual(updated['status'], 'pending_consent')
        self.assertGreater(updated['grant_revision'], app['grant_revision'])
        self.assertEqual(json.loads((self.root / 'media.json').read_text())['assets'], {})
        self.assertEqual([p.name for p in (self.root / 'installed/boo').iterdir()], [P.sha256(blob)])
        self.publish(self.good, 3)
        self.store.refresh()
        self.refused('app_revision_rollback', self.store.install, 'boo')
        self.store.uninstall('boo')
        self.assertFalse((self.root / 'installed/boo').exists())

    def test_helper_request_shape_is_closed(self):
        for raw in (b'{"op":"status"}', b'{"op":"exec","cmd":"id"}\n', b'{"op":"status","path":"/"}\n',
                    b'{"op":"act","id":"boo","verb":"media.play","args":{}}\n'):
            with self.assertRaises(P.PackageError):
                H.decode(raw)
        self.assertEqual(H.decode(b'{"op":"status"}\n'), {'op': 'status'})


class Auth:
    async def check(self, password=None):
        return 'epoch' if password in (None, 'right') else None


class StoreClient:
    """The routes' helper client, backed by a real Store in a temp dir."""
    def __init__(self, store):
        self.store, self.calls = store, []

    async def request(self, value):
        self.calls.append(value)
        return H.run(self.store, dict(value))


class RoutesCase(unittest.IsolatedAsyncioTestCase, StoreCase):
    @classmethod
    def setUpClass(cls):
        Keys.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        Keys.tearDownClass.__func__(cls)

    async def asyncSetUp(self):
        StoreCase.setUp(self)
        self.ctl_dir = tempfile.TemporaryDirectory()
        self.helper = StoreClient(self.store)
        self.control = R.Control(Path(self.ctl_dir.name), auth=Auth(), clock=__import__('time').monotonic, utc=lambda: 2000000000.)
        self.origin = 'https://mirror.test:8443'
        self.headers = {'Host': 'mirror.test:8443', 'Origin': self.origin}
        app = R.create_app(self.control, origin=self.origin, networks=['127.0.0.0/8'], apps_client=self.helper)
        self.indicator = R.indicator_for(self.control)
        self.indicator.awake = lambda: True
        self.renderer_paints, self.generation = True, None
        # card_extra: what the renderer adds to its card receipt. None = like the real page: stage true for a
        # stage card it has painted full screen. late_card: a receipt sent whatever the display holds now.
        self.card_extra, self.late_card = None, None
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.renderer = asyncio.create_task(self.paint())

    async def paint(self):
        """A fake renderer: ACKs whatever foreground card it has, like the kiosk does after painting."""
        while True:
            await asyncio.sleep(0.02)
            rows = [(k, r) for k, r in self.control.messages.items() if r['message']['placement'] != 'toast']
            card = ({'publisher': rows[-1][0][0], 'id': rows[-1][0][1], 'revision': rows[-1][1]['revision'],
                     'generation': self.generation or self.control.generation, 'state': 'shown'} if rows and self.renderer_paints else None)
            if card is not None:
                card.update({'stage': True} if self.card_extra is None and rows[-1][1]['message']['placement'] == 'stage' else self.card_extra or {})
            card = self.late_card or card
            self.indicator.acknowledge(self.indicator.indicator_seq, 0, 'shown' if self.indicator.kind else 'cleared',
                                       'cleared', card)

    async def asyncTearDown(self):
        self.renderer.cancel()
        await self.client.close()
        self.control.close()
        self.ctl_dir.cleanup()
        StoreCase.tearDown(self)

    async def login(self):
        r = await self.client.post('/owner/login', json={'password': 'right'}, headers=self.headers)
        v = await r.json()
        return {**self.headers, 'Cookie': r.headers['Set-Cookie'].split(';')[0], 'X-CSRF-Token': v['csrf']}

    async def post(self, path, value, headers):
        r = await self.client.post(path, json=value, headers=headers)
        return r.status, await r.json()


class Routes(RoutesCase):
    async def test_agents_anonymous_and_missing_csrf_get_nothing(self):
        for method, path in (('GET', '/owner/apps'), ('POST', '/owner/apps/store/refresh'), ('POST', '/owner/apps/boo/actions'),
                             ('GET', '/owner/apps/boo/media/face/clip')):
            r = await self.client.request(method, path, json={}, headers={**self.headers, 'Authorization': 'Bearer key'})
            self.assertEqual(r.status, 401)
        h = await self.login()
        status, value = await self.post('/owner/apps/store/refresh', {}, {k: v for k, v in h.items() if k != 'X-CSRF-Token'})
        self.assertEqual((status, value['error']), (403, 'csrf_required'))
        self.assertEqual(self.helper.calls, [])

    async def test_tier3_consent_needs_the_password_again(self):
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
        rev = app['grant_revision']
        W = P.CONSENT_WORDING
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'approved': ['display:stage'], 'wording': W}, h)
        self.assertEqual((status, value['error']), (401, 'apps_password_required'))
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'approved': ['display:stage'], 'password': 'right'}, h)
        self.assertEqual((status, value['error']), (400, 'apps_request_invalid'), 'no rendered wording version')
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'wording': W}, h)
        self.assertEqual((status, value['error']), (400, 'apps_request_invalid'))
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'approved': ['display:stage'], 'password': 'right', 'wording': W + 1}, h)
        self.assertEqual((status, value['error']), (409, 'app_consent_wording'))
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'approved': [[]], 'password': 'right', 'wording': W}, h)
        self.assertEqual((status, value['error']), (400, 'apps_request_invalid'))
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'approved': ['display:stage'], 'password': 'wrong', 'wording': W}, h)
        self.assertEqual(status, 401)
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'password': 'right'}, h)
        self.assertEqual((status, value['error']), (400, 'apps_request_invalid'))
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'approved': 'display:stage', 'password': 'right', 'wording': W}, h)
        self.assertEqual((status, value['error']), (400, 'apps_request_invalid'))
        self.assertFalse([c for c in self.helper.calls if c.get('op') == 'consent' and 'wording' not in c], 'nothing unbound reached the helper')
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': rev, 'approved': ['display:stage'], 'password': 'right', 'wording': W}, h)
        self.assertEqual((status, value['installed']['status'], value['installed']['granted']['capabilities']),
                         (200, 'granted', ['display:card', 'display:stage', 'media:play', 'panel']))

    async def test_store_install_consent_play_card_and_stop(self):
        h = await self.login()
        status, value = await self.post('/owner/apps/store/refresh', {}, h)
        self.assertEqual((status, value['store']['apps'][0]['id'], value['store']['apps'][0]['installed']), (200, 'boo', False))
        status, value = await self.post('/owner/apps/store/install', {'id': 'boo'}, h)
        app = value['installed']
        self.assertEqual((status, app['status'], app['panel'], app['publisher']), (200, 'pending_consent', None, 'LumenOS'))
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['error']), (409, 'app_not_granted'))
        self.assertEqual(self.control.messages, {})
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
        self.assertEqual((status, value['installed']['status'], value['installed']['panel']), (200, 'granted', PANEL))
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['installed']['playing']['media']), (200, 'creak'))
        card = self.control.messages[('app_boo', 'playing')]['message']
        self.assertEqual((card['placement'], card['title'], card['dismissible']), ('card', 'Boo is playing', False))
        self.assertIn('Creaky door', card['content']['body'])
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual((status, value['installed']['playing']), (200, None))
        self.assertEqual(self.control.messages, {})

    async def test_no_playback_unless_the_renderer_confirms_the_card(self):
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
        await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
        self.renderer_paints = False
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['error']), (409, 'app_card_not_visible'))
        self.assertEqual(self.control.messages, {})
        self.assertFalse(any(c['op'] == 'commit' for c in self.helper.calls))
        self.renderer_paints, self.indicator.awake = True, lambda: False
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['error']), (409, 'display_not_awake'))

    async def test_losing_the_card_or_the_display_stops_the_run(self):
        sys.modules['lumenos_apps_routes'].CUSTODY_POLL_S = 0.05
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
        await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
        for lose in ('paint', 'sleep'):
            status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
            self.assertEqual(status, 200)
            self.assertIsNotNone(self.media.request)
            if lose == 'paint':
                self.renderer_paints = False
            else:
                self.indicator.awake = lambda: False
            for _ in range(80):
                await asyncio.sleep(0.05)
                if self.media.request is None and not self.control.messages:
                    break
            self.assertIsNone(self.media.request, lose)
            self.assertEqual(self.control.messages, {}, lose)
            self.renderer_paints, self.indicator.awake = True, lambda: True

    async def granted(self):
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
        await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
        return h

    async def play(self, h):
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual(status, 200, value)
        return self.media.request

    def break_audit_and_auth(self):
        def broken(*_a, **_k):
            raise __import__('sqlite3').OperationalError('database or disk is full')
        async def no_auth(*_a, **_k):
            raise OSError('pam helper down')
        self.control.tokens.audit = broken
        self.control.auth.check = no_auth

    async def test_stop_revoke_and_remove_never_wait_on_audit_or_auth(self):
        h = await self.granted()
        for verb in ('stop', 'revoke', 'remove'):
            await self.play(h)
            saved = self.control.tokens.audit, self.control.auth.check
            self.break_audit_and_auth()
            try:
                if verb == 'stop':
                    status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
                elif verb == 'revoke':
                    status, _ = await self.post('/owner/apps/boo/revoke', {}, h)
                else:
                    r = await self.client.delete('/owner/apps/boo', headers=h)
                    status = r.status
            finally:
                self.control.tokens.audit, self.control.auth.check = saved
            self.assertEqual(status, 200, verb)
            self.assertIsNone(self.media.request, verb)
            self.assertEqual(self.control.messages, {}, verb)
            if verb == 'revoke':  # allow it again for the next case
                listing = await (await self.client.get('/owner/apps', headers=h)).json()
                await self.post('/owner/apps/boo/consent', {'grant_revision': listing['installed'][0]['grant_revision']}, h)

    async def test_an_old_watcher_never_stops_a_newer_run(self):
        sys.modules['lumenos_apps_routes'].CUSTODY_POLL_S = 0.2
        h = await self.granted()
        await self.play(h)
        await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        newer = await self.play(h)  # before the first watcher's next poll
        await asyncio.sleep(0.6)
        self.assertEqual(self.media.request, newer)
        self.assertIn(('app_boo', 'playing'), self.control.messages)

    async def test_a_cancelled_watcher_still_stops_its_run(self):
        sys.modules['lumenos_apps_routes'].CUSTODY_POLL_S = 0.2
        h = await self.granted()
        await self.play(h)
        watchers = [task for task in asyncio.all_tasks() if task.get_coro().__name__ == 'custody']
        self.assertEqual(len(watchers), 1)
        watchers[0].cancel()
        await asyncio.gather(watchers[0], return_exceptions=True)
        self.assertIsNone(self.media.request)
        self.assertEqual(self.control.messages, {})

    async def test_a_receipt_from_another_display_generation_never_counts(self):
        h = await self.granted()
        self.generation = 'f' * 32  # a renderer still holding an earlier control process's frame
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['error']), (409, 'app_card_not_visible'))
        self.assertIsNone(self.media.request)

    async def test_failed_start_takes_the_card_down(self):
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
        await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
        self.media.request, self.media.asset = 'other-run', 'chime'
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['error']), (409, 'media_busy'))
        self.assertEqual(self.control.messages, {})

    async def test_media_route_serves_only_granted_install_files(self):
        routes = sys.modules['lumenos_apps_routes']
        old = routes.APPS_ROOT, routes.OWNER_UID
        routes.APPS_ROOT, routes.OWNER_UID = self.root / 'installed', __import__('os').geteuid()
        try:
            h = await self.login()
            await self.post('/owner/apps/store/refresh', {}, h)
            self.root.chmod(0o755)
            app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers=h)
            self.assertEqual(r.status, 409)
            await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision']}, h)
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers={**h, 'Range': 'bytes=0-99'})
            self.assertEqual((r.status, r.headers['Content-Type'], len(await r.read())), (206, 'video/mp4', 100))
            self.assertIn("media-src 'self'", r.headers['Content-Security-Policy'])
            r = await self.client.get('/owner/apps/boo/media/face/poster', headers=h)
            self.assertEqual((r.status, await r.read()), (200, POSTER))
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers={**h, 'Range': 'bytes=-10'})
            self.assertEqual((r.status, await r.read()), (206, MP4[-10:]))
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers={**h, 'Range': 'bytes=%d-' % (len(MP4) + 5)})
            self.assertEqual(r.status, 416)
            # Bytes changed on disk after admission are never served.
            clip = next((self.root / 'installed/boo').glob('*/media/face.mp4'))
            data = clip.read_bytes()
            clip.write_bytes(data[:-1] + bytes([data[-1] ^ 0xff]))
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers=h)
            self.assertEqual(r.status, 503)
            for path in ('/owner/apps/boo/media/..%2Fpanel/clip', '/owner/apps/boo/media/face/source', '/owner/apps/boo/media/creak/poster'):
                r = await self.client.get(path, headers=h)
                self.assertEqual(r.status, 404, path)
            r = await self.client.get('/owner/apps/boo/media/face/clip', headers={k: v for k, v in h.items() if k != 'Cookie'})
            self.assertEqual(r.status, 401)
        finally:
            routes.APPS_ROOT, routes.OWNER_UID = old


if __name__ == '__main__':
    unittest.main()


class StageRoutes(RoutesCase):
    """Full-screen app video through the kiosk page: the owner action route holds the admitted
    picture for the one live run, the kiosk socket serves it only for that run, and the sound is
    the only thing started."""
    STAGE = {'verb': 'media.play', 'args': {'media': 'face', 'surface': 'stage'}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        routes = sys.modules['lumenos_apps_routes']
        old = routes.APPS_ROOT, routes.OWNER_UID, routes.CUSTODY_POLL_S
        routes.APPS_ROOT, routes.OWNER_UID, routes.CUSTODY_POLL_S = self.root / 'installed', os.geteuid(), 0.05
        self.addCleanup(lambda: [setattr(routes, k, v) for k, v in zip(('APPS_ROOT', 'OWNER_UID', 'CUSTODY_POLL_S'), old)])
        self.kiosk_path = Path(self.ctl_dir.name) / 'kiosk.sock'
        self.kiosk_runner = web.AppRunner(R.create_kiosk_app(self.control, uid=os.getuid()), access_log=None)
        await self.kiosk_runner.setup()
        await web.UnixSite(self.kiosk_runner, str(self.kiosk_path)).start()
        self.kiosk = ClientSession(connector=UnixConnector(path=str(self.kiosk_path)))

    async def asyncTearDown(self):
        await self.kiosk.close()
        await self.kiosk_runner.cleanup()
        await super().asyncTearDown()

    async def allowed(self, blob=None, approved=('display:stage',)):
        """Logged in, the video+sound test app installed and allowed (full screen approved with the password)."""
        self.publish(self.staged if blob is None else blob, revision=1)
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        self.root.chmod(0o755)
        app = (await self.post('/owner/apps/store/install', {'id': 'boo'}, h))[1]['installed']
        extra = {'approved': list(approved), 'password': 'right', 'wording': P.CONSENT_WORDING} if approved else {}
        status, value = await self.post('/owner/apps/boo/consent', {'grant_revision': app['grant_revision'], **extra}, h)
        self.assertEqual(status, 200, value)
        return h

    async def part(self, name, query=''):
        async with self.kiosk.get('http://localhost/stage/' + name + query) as r:
            return r.status, r.headers.get('Content-Type'), await r.read()

    async def feed(self):
        async with self.kiosk.get('http://localhost/display') as r:
            return (await r.json())['stage']

    async def frame_card(self):
        """The app's card as the kiosk page really receives it, checked by the page's own frame rule
        (lumenos-ui display-state.js: 0 < remaining_ms <= ttl_s * 1000, else the whole frame is dropped)
        and the display contract's ttl_s bounds."""
        bounds = json.loads((BASE / 'display-v1.json').read_text())['properties']['ttl_s']
        async with self.kiosk.get('http://localhost/display') as r:
            reply = await r.json()
        for entry in reply['display']['entries']:
            ttl = entry['message']['ttl_s']
            self.assertTrue(type(ttl) is int and bounds['minimum'] <= ttl <= bounds['maximum'], ttl)
            self.assertTrue(0 < entry['remaining_ms'] <= ttl * 1000, (entry['remaining_ms'], ttl))
        return next(e for e in reply['display']['entries'] if e['publisher'] == 'app_boo')

    async def gone(self):
        self.assertEqual(((await self.part('clip'))[0], (await self.part('poster'))[0], await self.feed()), (404, 404, None))
        self.assertIsNone(self.control.app_stage, 'the bytes are released, not only hidden')

    async def settle(self, done):
        for _ in range(100):
            if done():
                return
            await asyncio.sleep(0.05)
        self.fail('did not settle')

    AUDIO = {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}
    ACTIONS = '/owner/apps/boo/actions'

    async def waived(self, *names):
        self.indicator.awake.quiet = False
        self.control.face_sleep.current = lambda: {'mode': 'pass'}
        blob = package(self.pub_key, m=stage_manifest(exceptions=['stage-without-card', 'sound-without-card']))
        return await self.allowed(blob, ['display:stage', *names])

    def uses(self):
        rows = map(json.loads, (self.root / 'audit.jsonl').read_text().splitlines())
        return [r['exception'] for r in rows if r['event'] == 'app.exception']

    def committed_exceptions(self):
        rows = map(json.loads, (self.root / 'audit.jsonl').read_text().splitlines())
        return [r['exception'] for r in rows if r['event'] == 'app.action' and r['verb'] == 'media.play']

    async def test_playback_exceptions_keep_live_wake_word_glyph_and_audit_the_commit(self):
        h = await self.waived('stage-without-card', 'sound-without-card')
        lease = await self.indicator.lease('mic-listening', 10)
        for action in (self.AUDIO, self.STAGE):
            status, reply = await self.post(self.ACTIONS, action, h)
            self.assertEqual(status, 200, reply)
            self.assertIsNotNone(self.media.request)
            self.assertTrue(self.indicator.indicator_visible())
            self.assertEqual(self.indicator.kind, 'mic-listening')
            self.assertTrue(self.indicator.leases[lease['lease_id']]['confirmed'])
            if action == self.STAGE:
                self.assertIs((await self.feed())['without_card'], True)
            else:
                self.assertEqual(self.control.messages, {})
            await self.post(self.ACTIONS, {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual(self.committed_exceptions(), ['sound-without-card', 'stage-without-card'])

    async def test_protected_foreground_refuses_and_preempts_exception_playback(self):
        h = await self.waived('stage-without-card', 'sound-without-card')
        self.indicator.voice = {'state': 'listening', 'expires': self.control.clock() + 30}
        self.assertEqual((await self.post(self.ACTIONS, self.STAGE, h))[1]['error'], 'app_display_busy')
        self.indicator.voice = None
        key = ('platform_camera', 'viewing')
        self.control.messages[key] = {'revision': 1, 'expires': self.control.clock() + 30, 'message': {'placement': 'card'}}
        self.assertEqual((await self.post(self.ACTIONS, self.AUDIO, h))[1]['error'], 'app_display_busy')
        self.assertIn(key, self.control.messages)
        self.assertEqual(self.committed_exceptions(), [])
        del self.control.messages[key]
        self.assertEqual((await self.post(self.ACTIONS, self.STAGE, h))[0], 200)
        self.indicator.voice = {'state': 'listening', 'expires': self.control.clock() + 30}
        await self.settle(lambda: self.media.request is None)
        await self.gone()

    async def interrupt_stage_read(self, operation):
        from unittest import mock
        h = await self.waived('stage-without-card')
        if operation == 'update':
            self.publish(package(self.pub_key, m=stage_manifest(version='1.0.1', revision=2)), revision=2)
            self.assertEqual((await self.post('/owner/apps/store/refresh', {}, h))[0], 200)
        ready, resume = asyncio.Event(), asyncio.Event()
        read = sys.modules['lumenos_apps_routes'].read_media
        real = asyncio.to_thread

        async def hold(fn, *args, **kwargs):
            result = await real(fn, *args, **kwargs)
            if fn is read and result == POSTER:
                ready.set()
                await resume.wait()
            return result

        with mock.patch.object(asyncio, 'to_thread', hold):
            play = asyncio.create_task(self.post(self.ACTIONS, self.STAGE, h))
            try:
                await asyncio.wait_for(ready.wait(), 4)
                if operation == 'update':
                    status, reply = await self.post('/owner/apps/store/install', {'id': 'boo'}, h)
                    self.assertEqual(status, 200, reply)
                    self.assertEqual(reply['installed']['status'], 'pending_consent')
                else:
                    self.assertEqual((await self.post('/owner/apps/boo/revoke', {}, h))[0], 200)
            finally:
                resume.set()
            self.assertEqual((await play)[1]['error'], 'app_action_expired')
        self.assertNotIn(('app_boo', 'playing'), self.control.revisions)
        self.assertIsNone(self.media.request)
        await self.gone()

    async def test_revoke_during_final_stage_read_prevents_publication(self):
        await self.interrupt_stage_read('revoke')

    async def test_update_during_final_stage_read_prevents_publication(self):
        await self.interrupt_stage_read('update')

    async def test_sound_only_exception_preserves_stage_label_and_stop(self):
        h = await self.waived('sound-without-card')
        self.assertEqual((await self.post(self.ACTIONS, self.STAGE, h))[0], 200)
        self.assertNotIn('without_card', await self.feed())
        await self.post(self.ACTIONS, {'verb': 'media.stop', 'args': {}}, h)
        self.renderer_paints = False
        self.assertEqual((await self.post(self.ACTIONS, self.AUDIO, h))[0], 200)
        self.assertEqual(self.control.messages, {})
        await self.settle(lambda: any(c['op'] == 'renew' for c in self.helper.calls))
        self.assertIsNotNone(self.media.request)
        self.assertEqual(self.uses(), ['sound-without-card'])
        await self.post(self.ACTIONS, {'verb': 'media.stop', 'args': {}}, h)
        self.assertIsNone(self.media.request)

    async def test_picture_only_still_needs_stage_paint_and_stops_on_revoke(self):
        h = await self.waived('stage-without-card')
        self.assertEqual((await self.post(self.ACTIONS, self.AUDIO, h))[0], 200)
        self.assertIn(('app_boo', 'playing'), self.control.messages)
        await self.post(self.ACTIONS, {'verb': 'media.stop', 'args': {}}, h)
        self.renderer_paints = False
        play = asyncio.create_task(self.post(self.ACTIONS, self.STAGE, h))
        await self.settle(lambda: self.control.app_stage)
        self.assertIs((await self.feed())['without_card'], True)
        self.assertIsNone(self.media.request)
        self.assertEqual(self.uses(), ['stage-without-card'])
        self.renderer_paints = True
        self.assertEqual((await play)[0], 200)
        self.assertIsNotNone(self.media.request)
        self.assertEqual((await self.post('/owner/apps/boo/revoke', {}, h))[0], 200)
        self.assertIsNone(self.media.request)
        await self.gone()

    async def test_cardless_stop_after_manager_start_before_reply(self):
        h = await self.waived('sound-without-card')
        real = self.helper.request

        async def stop_before_reply(value):
            reply = await real(value)
            if value['op'] == 'commit':
                self.assertIsNotNone(self.media.request)
                await self.post(self.ACTIONS, {'verb': 'media.stop', 'args': {}}, h)
            return reply

        self.helper.request = stop_before_reply
        self.assertEqual((await self.post(self.ACTIONS, self.AUDIO, h))[1]['error'], 'app_action_expired')
        self.assertIsNone(self.media.request)

    async def test_stopped_before_stage_files_return_never_publishes(self):
        h = await self.waived('stage-without-card')
        ready, resume = asyncio.Event(), asyncio.Event()
        real = self.helper.request

        async def delay(value):
            reply = await real(value)
            if value['op'] == 'prepare':
                ready.set()
                await resume.wait()
            return reply

        self.helper.request = delay
        play = asyncio.create_task(self.post(self.ACTIONS, self.STAGE, h))
        await asyncio.wait_for(ready.wait(), 3)
        try:
            await self.post(self.ACTIONS, {'verb': 'media.stop', 'args': {}}, h)
        finally:
            resume.set()
        self.assertEqual((await play)[1]['error'], 'app_action_expired')
        self.assertNotIn(('app_boo', 'playing'), self.control.revisions)
        await self.gone()

    async def test_exception_cannot_override_sleep_or_quiet_or_failed_audit(self):
        h = await self.waived('stage-without-card', 'sound-without-card')
        self.indicator.awake.quiet = True
        self.assertEqual((await self.post(self.ACTIONS, self.STAGE, h))[1]['error'], 'display_not_awake')
        self.indicator.awake.quiet = False
        self.assertEqual((await self.post(self.ACTIONS, self.AUDIO, h))[0], 200)
        self.control.face_sleep.current = lambda: {'mode': 'off'}
        await self.settle(lambda: self.media.request is None)
        self.assertEqual((await self.post(self.ACTIONS, self.AUDIO, h))[1]['error'], 'display_not_awake')
        self.control.face_sleep.current = lambda: {'mode': 'full'}
        log = self.root / 'audit.jsonl'
        log.unlink()
        log.mkdir()
        self.assertEqual((await self.post(self.ACTIONS, self.STAGE, h))[1]['error'], 'audit_unavailable')
        self.assertIsNone(self.media.request)
        await self.gone()

    async def test_play_serves_the_admitted_picture_for_this_run_only_and_starts_the_sound(self):
        h = await self.allowed()
        self.assertEqual(((await self.part('clip'))[0], (await self.part('poster'))[0], await self.feed()), (404, 404, None))  # before any run
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['installed']['playing']), (200, {'media': 'face', 'surface': 'stage', 'title': 'Face'}))
        row = self.control.messages[('app_boo', 'playing')]
        self.assertEqual((row['message']['placement'], row['message']['title']), ('stage', 'Boo is playing'))
        self.assertEqual(await self.feed(), {'publisher': 'app_boo', 'id': 'playing', 'revision': row['revision'], 'seconds': 12.0})
        # What the kiosk page matches on: stage names the placed foreground card exactly, and the sound's
        # request id is the form the page waits for in the media status before it starts the picture.
        async with self.kiosk.get('http://localhost/display') as r:
            reply = await r.json()
        entry = [e for e in reply['display']['entries'] if e['message']['placement'] == 'stage']
        self.assertEqual([(e['publisher'], e['message']['id'], e['revision']) for e in entry],
                         [(reply['stage']['publisher'], reply['stage']['id'], reply['stage']['revision'])])
        self.assertTrue(type(reply['stage']['revision']) is int and reply['stage']['revision'] >= 1 and 0 < reply['stage']['seconds'] <= 15)
        self.assertRegex(self.media.request, r'^app-[0-9a-f]{32}$')
        self.assertEqual((await self.frame_card())['message']['ttl_s'], 14 + sys.modules['lumenos_apps_stage'].CARD_WAIT_S)
        async with self.kiosk.get('http://localhost/stage/clip') as r:
            self.assertEqual(r.headers['Cache-Control'], 'no-store')
        self.assertEqual(await self.part('clip'), (200, 'video/mp4', MP4))
        self.assertEqual(await self.part('poster'), (200, 'image/webp', POSTER))
        for name in ('clip', 'poster'):
            for query in ('?id=face', '?revision=1', '?'):
                self.assertEqual((await self.part(name, query))[0], 400 if query != '?' else 200, name + query)
        for path in ('/stage', '/stage/face', '/stage/clip/face', '/stage/boo/face/clip'):
            async with self.kiosk.get('http://localhost' + path) as r:
                self.assertEqual(r.status, 404, path)
        async with self.kiosk.post('http://localhost/stage/clip', json={}) as r:
            self.assertEqual(r.status, 405)
        # Only the companion sound was started, with the admitted scaled bytes and the bounded deadline.
        starts = [c for c in self.media.calls if c['op'] == 'start']
        self.assertEqual([(c['asset_id'], c['deadline_s'], c['sha256']) for c in starts],
                         [('app_boo_creak', 13.0, hashlib.sha256(M.scaled_wav(WAV, 0.8)).hexdigest())])
        # Stop: sound, card and picture go together.
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual((status, value['installed']['playing'], self.media.request, self.control.messages), (200, None, None, {}))
        await self.gone()

    async def test_the_kiosk_socket_is_peer_checked_and_the_owner_site_has_no_stage_read(self):
        h = await self.allowed()
        await self.post('/owner/apps/boo/actions', self.STAGE, h)
        other = Path(self.ctl_dir.name) / 'other.sock'
        runner = web.AppRunner(R.create_kiosk_app(self.control, uid=os.getuid() + 1), access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.UnixSite(runner, str(other)).start()
        async with ClientSession(connector=UnixConnector(path=str(other))) as c:
            async with c.get('http://localhost/stage/clip') as r:
                self.assertEqual(r.status, 403)
        for path in ('/stage/clip', '/stage/poster', '/owner/apps/stage/clip'):
            r = await self.client.get(path, headers=h)
            self.assertEqual(r.status, 404, path)

    async def test_the_kiosk_web_proxy_reads_the_same_bytes(self):
        from importlib.machinery import SourceFileLoader
        loader = SourceFileLoader('web_server_stage', str(ROOT / 'services/lumenos-kiosk/lumenos-web'))
        spec = importlib.util.spec_from_loader('web_server_stage', loader)
        WEB = importlib.util.module_from_spec(spec)
        loader.exec_module(WEB)
        WEB.pwd = type('Pwd', (), {'getpwnam': staticmethod(lambda name: type('U', (), {'pw_uid': os.getuid()}))})
        read = lambda path: asyncio.to_thread(WEB.control_stage, path, socket_path=str(self.kiosk_path))
        h = await self.allowed()
        self.assertEqual((await read('/stage/clip'), await read('/stage/poster')), (None, None))
        await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual(await read('/stage/clip'), ('video/mp4', MP4))
        self.assertEqual(await read('/stage/poster'), ('image/webp', POSTER))
        self.assertEqual((await asyncio.to_thread(WEB.control_request, 'GET', '/display', socket_path=str(self.kiosk_path)))['stage']['publisher'], 'app_boo')
        await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual((await read('/stage/clip'), await read('/stage/poster')), (None, None))
        self.assertLessEqual(sys.modules['lumenos_apps_stage'].CLIP_MAX, WEB.STAGE_LIMIT)

    async def test_no_receipt_means_no_sound_and_the_stage_is_cleared(self):
        h = await self.allowed()
        self.renderer_paints = False
        request = asyncio.create_task(self.post('/owner/apps/boo/actions', self.STAGE, h))
        # While the platform waits for the receipt the page can already fetch the picture: it has to
        # paint the first frame before it may send one.
        await self.settle(lambda: self.control.messages)
        self.assertEqual(await self.part('clip'), (200, 'video/mp4', MP4))
        self.assertEqual((await self.feed())['publisher'], 'app_boo')
        status, value = await request
        self.assertEqual((status, value['error']), (409, 'app_card_not_visible'))
        self.assertEqual((self.control.messages, self.media.request), ({}, None))
        self.assertFalse([c for c in self.helper.calls if c['op'] == 'commit'])
        self.assertFalse([c for c in self.media.calls if c['op'] == 'start'])
        await self.gone()

    async def reduce_during_commit(self, how):
        """The owner stops (or turns off, or removes) the app while the helper commit of a Play is
        awaited: 'before' it reaches the helper, or 'after' the helper started the sound but before
        the route hears of it. Either way nothing is left playing, the Play is refused, and card
        and stage are cleared."""
        h = await self.allowed()
        real = self.helper.request
        for value in (self.STAGE, self.AUDIO):
            for when in ('before', 'after'):
                name = '%s %s %s' % (value['args']['surface'], how, when)
                entered, release = asyncio.Event(), asyncio.Event()

                async def held(request, when=when, entered=entered, release=release):
                    if request['op'] != 'commit':
                        return await real(request)
                    reply = await real(request) if when == 'after' else None
                    entered.set()
                    await release.wait()
                    return reply if when == 'after' else await real(request)
                self.helper.request = held
                self.media.calls.clear()
                task = asyncio.create_task(self.post('/owner/apps/boo/actions', value, h))
                await asyncio.wait_for(entered.wait(), 5)
                self.assertIn(('app_boo', 'playing'), self.control.messages, name)
                started = [c for c in self.media.calls if c['op'] == 'start']
                self.assertEqual(len(started), 1 if when == 'after' else 0, name)
                if how == 'stop':
                    status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
                elif how == 'revoke':
                    status, _ = await self.post('/owner/apps/boo/revoke', {}, h)
                else:
                    status = (await self.client.delete('/owner/apps/boo', headers=h)).status
                self.assertEqual((status, self.control.messages, self.media.request), (200, {}, None), name)
                if when == 'after':   # the start had been sent: it was stopped by exactly its request id
                    self.assertEqual([c for c in self.media.calls if c['op'] == 'stop'][0]['expect_request_id'], started[0]['request_id'], name)
                calls = len(self.media.calls)
                release.set()
                status, reply = await task
                self.assertEqual(status, 409 if reply.get('error') != 'app_not_installed' else 404, (name, reply))
                self.assertIn(reply['error'], ('app_card_not_visible',) if when == 'after' else
                              ('app_action_invalid', 'app_action_expired', 'app_not_granted', 'app_not_installed'), name)
                self.assertFalse([c for c in self.media.calls[calls:] if c['op'] == 'start'], name + ': nothing starts after it returned')
                self.assertEqual((self.control.messages, self.media.request), ({}, None), name)
                await self.gone()
                self.assertFalse([t for t in asyncio.all_tasks() if t.get_coro().__name__ == 'custody'], name + ': no watcher for a refused play')
                # The app can be played again afterwards.
                self.helper.request = real
                if how == 'remove':
                    await self.post('/owner/apps/store/install', {'id': 'boo'}, h)
                if how != 'stop':
                    listing = await (await self.client.get('/owner/apps', headers=h)).json()
                    status, reply = await self.post('/owner/apps/boo/consent', {'grant_revision': listing['installed'][0]['grant_revision'],
                                                                              'approved': ['display:stage'], 'password': 'right', 'wording': P.CONSENT_WORDING}, h)
                    self.assertEqual(status, 200, reply)
                status, reply = await self.post('/owner/apps/boo/actions', value, h)
                self.assertEqual((status, reply['installed']['playing']['surface']), (200, value['args']['surface']), name)
                self.assertIsNotNone(self.media.request, name)
                status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
                self.assertEqual((status, self.media.request, self.control.messages), (200, None, {}), name)
                await self.settle(lambda: not [t for t in asyncio.all_tasks() if t.get_coro().__name__ == 'custody'])

    async def test_stop_during_the_commit_needs_no_audit_or_password_check(self):
        h = await self.allowed()
        real, entered, release = self.helper.request, asyncio.Event(), asyncio.Event()

        async def held(request):
            if request['op'] == 'commit':
                entered.set()
                await release.wait()
            return await real(request)
        self.helper.request = held
        task = asyncio.create_task(self.post('/owner/apps/boo/actions', self.STAGE, h))
        await asyncio.wait_for(entered.wait(), 5)
        saved = self.control.tokens.audit, self.control.auth.check, self.store.audit
        def broken(*_a, **_k):
            raise __import__('sqlite3').OperationalError('database or disk is full')

        async def no_auth(*_a, **_k):
            raise OSError('pam helper down')
        self.control.tokens.audit, self.control.auth.check = broken, no_auth
        self.store.audit = lambda *a, **k: (_ for _ in ()).throw(P.PackageError('audit_unavailable'))
        try:
            status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        finally:
            self.control.tokens.audit, self.control.auth.check, self.store.audit = saved
        self.assertEqual((status, self.control.messages), (200, {}))
        release.set()
        status, reply = await task
        self.assertEqual((status, reply['error']), (409, 'app_action_invalid'))
        self.assertFalse([c for c in self.media.calls if c['op'] == 'start'])
        await self.gone()

    async def test_sleep_or_a_lost_session_during_the_commit_stops_the_run_it_started(self):
        h = await self.allowed()
        real = self.helper.request
        for lose, code in (('sleep', 'display_not_awake'), ('session', 'app_action_expired')):
            sessions = dict(self.control.sessions)

            async def lost(request):
                reply = await real(request)
                if request['op'] == 'commit':
                    if lose == 'sleep':
                        self.indicator.awake = lambda: False
                    else:
                        self.control.sessions.clear()
                return reply
            self.helper.request = lost
            self.media.calls.clear()
            status, reply = await self.post('/owner/apps/boo/actions', self.STAGE, h)
            self.assertEqual((status, reply['error']), (409, code), lose)
            ops = [c for c in self.media.calls if c['op'] in ('start', 'stop')]
            self.assertEqual(([c['op'] for c in ops], ops[1]['expect_request_id']), (['start', 'stop'], ops[0]['request_id']), lose)
            self.assertEqual((self.media.request, self.control.messages), (None, {}), lose)
            self.indicator.awake, self.helper.request = (lambda: True), real
            self.control.sessions.update(sessions)
            await self.gone()

    async def test_a_lost_start_reply_or_an_unconfirmed_retirement_never_reports_playing(self):
        h = await self.allowed()
        # The manager's reply to the start is lost: the run may exist. The play is refused, the card and
        # stage are cleared, and Stop still finds that run by its request id.
        self.media.lost_start_reply = True
        status, reply = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, reply['error'], self.control.messages), (503, 'media_unavailable', {}))
        await self.gone()
        lost = self.media.request
        self.assertIsNotNone(lost)
        self.media.lost_start_reply = False
        status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual((status, self.media.request), (200, None))
        self.assertEqual([c for c in self.media.calls if c['op'] == 'stop'][-1]['expect_request_id'], lost)
        # Stop while a commit is in flight, and the manager will not confirm the run gone: Stop does not
        # report completion, the play is refused, and no later start is accepted until it is gone.
        real, entered, release = self.helper.request, asyncio.Event(), asyncio.Event()

        async def held(request):
            reply = await real(request)
            if request['op'] == 'commit':
                entered.set()
                await release.wait()
            return reply
        self.helper.request = held
        task = asyncio.create_task(self.post('/owner/apps/boo/actions', self.STAGE, h))
        await asyncio.wait_for(entered.wait(), 5)
        self.media.stuck = True
        status, reply = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual((status, reply['error'], self.control.messages), (409, 'app_stop_unconfirmed', {}))
        release.set()
        status, reply = await task
        self.assertEqual((status, reply['error']), (409, 'app_card_not_visible'))
        await self.gone()
        self.helper.request = real
        status, reply = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, reply['error']), (409, 'media_unretired'))
        self.assertEqual(len([c for c in self.media.calls if c['op'] == 'start']), 2, 'the lost one and the in-flight one, nothing since')
        self.media.stuck = False
        self.media.request = self.media.asset = None
        status, reply = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual(status, 200, reply)

    async def test_the_owner_route_reports_an_unproven_stop_as_unconfirmed_and_still_clears_the_card(self):
        from unittest import mock
        h = await self.allowed()
        status, _ = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual(status, 200)
        prepared = self.store.prepare('boo', {'media': 'creak', 'surface': 'audio'}, SESSION)   # another play, prepared and waiting
        with mock.patch.object(self.store, 'save', side_effect=OSError('state write failure')), \
                mock.patch.object(Path, 'unlink', side_effect=OSError('action removal failure')):
            status, reply = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual((status, reply['error']), (409, 'app_stop_unconfirmed'))
        self.assertEqual((self.media.request, self.control.messages), (None, {}), 'the run is stopped and the card and stage are gone all the same')
        await self.gone()
        status, reply = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        self.assertEqual(status, 200, reply)
        self.refused('app_action_invalid', self.store.commit, 'boo', prepared['token'], SESSION)

    async def test_stop_during_the_commit_leaves_nothing_playing_and_the_play_is_refused(self):
        await self.reduce_during_commit('stop')

    async def test_turning_the_app_off_during_the_commit_leaves_nothing_playing(self):
        await self.reduce_during_commit('revoke')

    async def test_removing_the_app_during_the_commit_leaves_nothing_playing(self):
        await self.reduce_during_commit('remove')

    async def test_another_card_during_the_commit_stops_the_run_it_started(self):
        h = await self.allowed()
        real = self.helper.request
        for value in (self.STAGE, self.AUDIO):
            async def retired(request):
                reply = await real(request)
                if request['op'] == 'commit':   # another foreground card took the display meanwhile
                    self.control.messages = {('agent', 'note'): dict(self.control.messages[('app_boo', 'playing')], publisher='agent')}
                return reply
            self.helper.request = retired
            self.media.calls.clear()
            status, reply = await self.post('/owner/apps/boo/actions', value, h)
            self.assertEqual((status, reply['error']), (409, 'app_card_not_visible'), value)
            ops = [c for c in self.media.calls if c['op'] in ('start', 'stop')]
            self.assertEqual([c['op'] for c in ops], ['start', 'stop'])
            self.assertEqual(ops[1]['expect_request_id'], ops[0]['request_id'])
            self.assertIsNone(self.media.request)
            self.helper.request, self.control.messages = real, {}
            await self.gone()

    async def test_a_late_receipt_after_stop_or_retirement_starts_nothing(self):
        self.h = await self.allowed()
        for value in (self.STAGE, self.AUDIO):
            for how in ('stop', 'retired'):
                name = value['args']['surface'] + ' ' + how
                self.renderer_paints, self.late_card = False, None
                task = await self.waiting(value)
                revision = self.control.messages[('app_boo', 'playing')]['revision']
                if how == 'stop':
                    status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, self.h)
                    self.assertEqual((status, self.control.messages), (200, {}), name)
                else:   # another foreground card took the display
                    self.control.messages = {('agent', 'note'): dict(self.control.messages[('app_boo', 'playing')], publisher='agent')}
                self.assertFalse(task.done(), name)
                # The page's receipt for the card it had painted arrives only now.
                self.late_card = {'publisher': 'app_boo', 'id': 'playing', 'revision': revision, 'generation': self.control.generation,
                                  'state': 'shown', 'stage': True}
                status, reply = await task
                self.assertEqual((status, reply['error']), (409, 'app_card_not_visible'), name)
                self.assertFalse([c for c in self.helper.calls if c['op'] == 'commit'], name)
                self.assertFalse([c for c in self.media.calls if c['op'] == 'start'], name)
                self.assertIsNone(self.media.request, name)
                self.assertNotIn(('app_boo', 'playing'), self.control.messages, name)
                self.late_card, self.control.messages = None, {}
                await self.gone()

    async def test_a_stage_card_is_confirmed_only_by_a_receipt_that_says_the_layer_is_painted(self):
        self.h = await self.allowed()
        skew = self.skewed()
        # A page without the stage layer confirms the text card like any card: with or without stage:false, not enough.
        for extra in ({}, {'stage': False}):
            self.card_extra = extra
            task = await self.waiting(self.STAGE)
            await asyncio.sleep(0.2)
            self.assertFalse(task.done(), extra)
            skew[0] += sys.modules['lumenos_apps_stage'].CARD_WAIT_S
            status, value = await task
            self.assertEqual((status, value['error'], self.control.messages, self.media.request), (409, 'app_card_not_visible', {}, None), extra)
            self.assertFalse([c for c in self.helper.calls if c['op'] == 'commit'])
            await self.gone()
        self.card_extra = {'stage': True}
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, self.h)
        self.assertEqual((status, value['installed']['playing']['surface']), (200, 'stage'))
        # The layer goes (video failed, torn down) while the text card stays: the sound stops.
        self.card_extra = {}
        await self.settle(lambda: self.media.request is None and not self.control.messages)
        await self.gone()
        # An ordinary card is confirmed, and kept, whatever the marker says.
        for extra in ({}, {'stage': False}, {'stage': True}):
            self.card_extra = extra
            status, value = await self.post('/owner/apps/boo/actions', self.AUDIO, self.h)
            self.assertEqual((status, value['installed']['playing']['surface']), (200, 'audio'), extra)
            await asyncio.sleep(0.3)   # several custody polls
            self.assertIsNotNone(self.media.request, extra)
            await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, self.h)

    async def test_the_receipt_marker_is_one_optional_boolean_and_the_feed_advertises_it(self):
        async with self.kiosk.get('http://localhost/display') as r:
            self.assertEqual((await r.json())['ack'], {'card': True, 'epoch': True, 'stage': True})
        self.renderer.cancel()
        card = {'publisher': 'app_boo', 'id': 'playing', 'revision': 1, 'generation': self.control.generation, 'state': 'shown'}
        ack = {'indicator_seq': 0, 'voice_seq': 0, 'indicator': 'cleared', 'voice': 'cleared'}
        for extra, status in (({}, 200), ({'stage': True}, 200), ({'stage': False}, 200), ({'stage': 1}, 400), ({'stage': 'true'}, 400),
                              ({'stage': None}, 400), ({'stage': {}}, 400), ({'staged': True}, 400), ({'stage': True, 'layer': 'x'}, 400)):
            async with self.kiosk.post('http://localhost/ack', json={**ack, 'card': {**card, **extra}}) as r:
                self.assertEqual(r.status, status, extra)
            if status == 200:
                self.assertEqual(self.indicator.card_visible('app_boo', 'playing', 1, self.control.generation), True, extra)
                self.assertEqual(self.indicator.card_visible('app_boo', 'playing', 1, self.control.generation, True), extra == {'stage': True}, extra)
        # A cleared card never counts as a painted stage.
        async with self.kiosk.post('http://localhost/ack', json={**ack, 'card': {**card, 'state': 'cleared', 'stage': True}}) as r:
            self.assertEqual(r.status, 200)
        self.assertFalse(self.indicator.card_visible('app_boo', 'playing', 1, self.control.generation, True))

    async def test_an_oversized_clip_or_poster_is_refused_on_its_size_before_it_is_read(self):
        stage, routes = sys.modules['lumenos_apps_stage'], sys.modules['lumenos_apps_routes']
        self.assertEqual((stage.CLIP_MAX, stage.POSTER_MAX), (8 * 1024 * 1024, 2 * 1024 * 1024))
        self.h = await self.allowed()
        reads, real = [], os.read

        def counted(fd, n):
            reads.append(n)
            return real(fd, n)
        for name, limit in (('CLIP_MAX', len(MP4) - 1), ('POSTER_MAX', len(POSTER) - 1)):
            old = getattr(stage, name)
            setattr(stage, name, limit)
            routes.os.read, reads[:] = counted, []
            try:
                status, value = await self.post('/owner/apps/boo/actions', self.STAGE, self.h)
            finally:
                routes.os.read = real
                setattr(stage, name, old)
            self.assertEqual((status, value['error'], self.control.messages, self.media.request), (409, 'app_stage_unavailable', {}, None), name)
            self.assertEqual(sum(reads), 0 if name == 'CLIP_MAX' else len(MP4), name + ': the oversized file itself was never read')
            self.assertFalse([c for c in self.helper.calls if c['op'] == 'commit'])
            await self.gone()
        status, _ = await self.post('/owner/apps/boo/actions', self.STAGE, self.h)
        self.assertEqual(status, 200)

    def skewed(self):
        """The control and indicator clocks, movable: returns the list whose [0] is seconds added."""
        skew, real = [0.0], self.control.clock
        self.control.clock = self.indicator.clock = lambda: real() + skew[0]
        waits, wait_card = [], self.indicator.wait_card

        def recorded(*args, **kwargs):
            waits.append((args[4:], kwargs))
            return wait_card(*args, **kwargs)
        self.indicator.wait_card = recorded
        self.waits = waits
        return skew

    async def waiting(self, value):
        task = asyncio.create_task(self.post('/owner/apps/boo/actions', value, self.h))
        await self.settle(lambda: self.control.messages)
        return task

    async def test_a_receipt_after_five_seconds_still_starts_the_sound_and_keeps_the_full_run(self):
        self.h = await self.allowed()
        skew = self.skewed()
        self.renderer_paints = False
        task = await self.waiting(self.STAGE)
        wait = sys.modules['lumenos_apps_stage'].CARD_WAIT_S
        entry = await self.frame_card()   # while awaited: the wait is in the published ttl_s, not only in the expiry
        self.assertEqual((entry['message']['ttl_s'], entry['message']['placement']), (14 + wait, 'stage'))
        self.assertGreater(entry['remaining_ms'], (14 + wait - 1) * 1000)
        skew[0] += 5.0
        self.now[0] += 5.0        # the helper's clock too: the prepared action (10 s) outlives the wait
        await asyncio.sleep(0.3)  # more than one poll of the wait
        self.assertFalse(task.done(), 'still waiting at 5 s')
        shown = (await self.frame_card())['message']
        self.assertEqual(shown['ttl_s'], 14 + wait)
        seq = self.control.seq
        self.assertEqual(await self.part('clip'), (200, 'video/mp4', MP4))   # card and picture are still there
        self.renderer_paints = True
        status, value = await task
        self.assertEqual((status, value['installed']['playing']['surface']), (200, 'stage'))
        self.assertEqual([c['deadline_s'] for c in self.media.calls if c['op'] == 'start'], [13.0])
        # The card lasts video + 2 s from the start of the sound, not from when it was shown.
        row = self.control.messages[('app_boo', 'playing')]
        left = row['expires'] - self.control.clock()
        # The published message is untouched (the kiosk page refuses a frame whose message changed
        # under an unchanged revision, lumenos-ui display-state.js): only the time left moves.
        self.assertEqual(row['message'], shown)
        self.assertTrue(13.0 < left <= 14.0, left)
        entry = await self.frame_card()
        self.assertEqual((entry['message']['ttl_s'], entry['revision']), (14 + wait, row['revision']))
        self.assertTrue(13000 < entry['remaining_ms'] <= 14000, entry['remaining_ms'])
        self.assertGreater(self.control.seq, seq, 'the page is told the card changed')
        # The longest clip admission allows (15 s) stays inside the contract: 15 + 2 + the wait.
        self.assertLessEqual(P.CEILINGS['stageMaxS'] + A.CARD_GRACE_S + wait,
                             json.loads((BASE / 'display-v1.json').read_text())['properties']['ttl_s']['maximum'])
        skew[0] += 12.5           # the whole clip later the card, the picture and the sound's custody are still held
        await asyncio.sleep(0.2)
        self.assertEqual((await self.part('clip'))[0], 200)
        self.assertIsNotNone(self.media.request)
        self.assertEqual(self.waits, [((sys.modules['lumenos_apps_stage'].CARD_WAIT_S,), {'stage': True})])
        self.assertEqual(sys.modules['lumenos_apps_stage'].CARD_WAIT_S, 6)
        self.assertLessEqual(sys.modules['lumenos_apps_stage'].CARD_WAIT_S + 2, A.PREPARE_TTL_S, 'the prepared action outlives the wait')

    async def test_no_receipt_within_six_seconds_starts_nothing_and_clears_card_and_stage(self):
        self.h = await self.allowed()
        skew = self.skewed()
        self.renderer_paints = False
        task = await self.waiting(self.STAGE)
        skew[0] += 5.0            # the little real time the test itself takes is on top of this
        await asyncio.sleep(0.3)
        self.assertFalse(task.done(), 'a stage card is still awaited after 3 s')
        self.assertIn(('app_boo', 'playing'), self.control.messages, 'and has not expired while awaited')
        await self.frame_card()
        skew[0] += 1.0
        status, value = await task
        self.assertEqual((status, value['error']), (409, 'app_card_not_visible'))
        self.assertEqual((self.control.messages, self.media.request), ({}, None))
        self.assertFalse([c for c in self.helper.calls if c['op'] == 'commit'])
        self.assertFalse([c for c in self.media.calls if c['op'] == 'start'])
        await self.gone()

    async def test_a_sound_card_still_waits_three_seconds_and_lasts_from_when_it_was_shown(self):
        self.h = await self.allowed()
        skew = self.skewed()
        audio = {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}
        self.renderer_paints = False
        task = await self.waiting(audio)
        row = self.control.messages[('app_boo', 'playing')]
        self.assertTrue(4.5 < row['expires'] - self.control.clock() <= 5.0, 'no wait added to a sound card')
        entry = await self.frame_card()
        self.assertEqual((entry['message']['ttl_s'], entry['message']['placement']), (5, 'card'))
        skew[0] += 2.0
        await asyncio.sleep(0.3)
        self.assertFalse(task.done())
        skew[0] += 1.0
        status, value = await task
        self.assertEqual((status, value['error'], self.control.messages, self.media.request), (409, 'app_card_not_visible', {}, None))
        self.assertEqual(self.waits, [((), {'stage': False})], 'the default wait, indicator.CARD_WAIT_S')
        self.assertEqual(R.INDICATOR.CARD_WAIT_S, 3)
        # Confirmed late (2 s): the card's life is not re-armed for audio.
        self.now[0] += 20
        task = await self.waiting(audio)
        shown = self.control.messages[('app_boo', 'playing')]['expires']
        skew[0] += 2.0
        self.renderer_paints = True
        status, _ = await task
        self.assertEqual((status, self.control.messages[('app_boo', 'playing')]['expires']), (200, shown))
        self.assertEqual((await self.frame_card())['message']['ttl_s'], 5)

    async def test_asleep_missing_grant_and_soundless_video_are_refused_before_anything_shows(self):
        h = await self.allowed()
        self.indicator.awake = lambda: False
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['error']), (409, 'display_not_awake'))
        self.assertFalse([c for c in self.helper.calls if c['op'] in ('prepare', 'media_file')])
        self.indicator.awake = lambda: True
        # Going dark while the picture is being read: still no card.
        calls = self.helper.calls

        class Sleepy(list):
            def append(inner, value):
                list.append(inner, value)
                if value.get('op') == 'media_file':
                    self.indicator.awake = lambda: False
        self.helper.calls = Sleepy(calls)
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['error'], self.control.messages), (409, 'display_not_awake', {}))
        self.indicator.awake = lambda: True
        await self.gone()
        # The owner turned the app off and allowed it again without ticking full screen.
        await self.post('/owner/apps/boo/revoke', {}, h)
        listing = await (await self.client.get('/owner/apps', headers=h)).json()
        await self.post('/owner/apps/boo/consent', {'grant_revision': listing['installed'][0]['grant_revision']}, h)
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['error']), (409, 'app_grant_missing'))
        self.assertEqual((self.control.messages, self.media.request), ({}, None))
        self.assertFalse([c for c in self.media.calls if c['op'] == 'start'])
        await self.gone()

    async def test_an_app_without_a_video_sound_behaves_as_before(self):
        h = await self.allowed(blob=self.good)
        listing = await (await self.client.get('/owner/apps', headers=h)).json()
        self.assertEqual([(m['id'], m['stage']) for m in listing['installed'][0]['media']], [('creak', False), ('face', False)])
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['error']), (409, 'app_stage_unavailable'))
        self.assertEqual((self.control.messages, self.media.request), ({}, None))
        self.assertFalse([c for c in self.helper.calls if c['op'] in ('media_file', 'commit')])
        await self.gone()
        status, value = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual((status, value['installed']['playing']), (200, {'media': 'creak', 'surface': 'audio', 'title': 'Creaky door'}))
        self.assertEqual(self.control.messages[('app_boo', 'playing')]['message']['placement'], 'card')
        self.assertEqual([c['asset_id'] for c in self.media.calls if c['op'] == 'start'], ['app_boo_creak'])
        await self.gone()   # an audio run never stages anything

    async def test_a_superseded_revision_gets_nothing(self):
        h = await self.allowed()
        await self.post('/owner/apps/boo/actions', self.STAGE, h)
        first = (await self.feed())['revision']
        await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        await self.post('/owner/apps/boo/actions', self.STAGE, h)
        second = await self.feed()
        self.assertEqual((second['revision'], (await self.part('clip'))[2]), (first + 1, MP4))
        # The card moved on to a revision this run does not own: its bytes are not that card's.
        self.control.messages[('app_boo', 'playing')]['revision'] += 1
        await self.gone()
        await self.settle(lambda: self.media.request is None)
        # An audio run of the same app replaces the card: nothing of the earlier picture is left to fetch.
        await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((await self.part('clip'))[0], 200)
        await self.post('/owner/apps/boo/actions', {'verb': 'media.stop', 'args': {}}, h)
        status, _ = await self.post('/owner/apps/boo/actions', {'verb': 'media.play', 'args': {'media': 'creak', 'surface': 'audio'}}, h)
        self.assertEqual(status, 200)
        await self.gone()

    async def test_another_foreground_card_or_expiry_ends_the_stage(self):
        h = await self.allowed()
        await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((await self.part('clip'))[0], 200)
        # Any other foreground card retires the app's card (regions-v2); the picture goes with it and custody stops the sound.
        self.control.messages = {('agent', 'note'): dict(self.control.messages[('app_boo', 'playing')], publisher='agent')}
        await self.gone()
        await self.settle(lambda: self.media.request is None)
        self.control.messages = {}
        await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.control.messages[('app_boo', 'playing')]['expires'] = self.control.clock() - 1
        await self.gone()
        await self.settle(lambda: self.media.request is None)

    async def test_losing_the_receipt_or_the_display_stops_the_sound_and_clears_the_stage(self):
        h = await self.allowed()
        for lose in ('paint', 'sleep'):
            status, _ = await self.post('/owner/apps/boo/actions', self.STAGE, h)
            self.assertEqual((status, (await self.part('clip'))[0]), (200, 200), lose)
            self.assertIsNotNone(self.media.request)
            if lose == 'paint':
                self.renderer_paints = False
            else:
                self.indicator.awake = lambda: False
            await self.settle(lambda: self.media.request is None and not self.control.messages)
            self.assertEqual([c for c in self.media.calls if c['op'] == 'stop'][-1]['expect_instance'], 'mgr-1')
            await self.gone()
            self.renderer_paints, self.indicator.awake = True, lambda: True

    async def test_a_changed_file_on_disk_fails_the_digest_check_and_nothing_plays(self):
        h = await self.allowed()
        for name in ('media/face.mp4', 'media/face.webp', 'stream/creak.wav'):
            target = next((self.root / 'installed/boo').glob('*/' + name))
            data = target.read_bytes()
            target.write_bytes(data[:-1] + bytes([data[-1] ^ 0xff]))
            status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
            self.assertEqual((status, value['error']), (503, 'apps_reply_invalid' if name.startswith('media/') else 'media_unavailable'), name)
            self.assertEqual((self.control.messages, self.media.request), ({}, None), name)
            await self.gone()
            target.write_bytes(data)
        self.assertFalse([c for c in self.helper.calls if c['op'] == 'commit'][1:], 'only the changed sound got as far as a commit')
        status, _ = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, (await self.part('clip'))[2]), (200, MP4))

    async def test_a_picture_other_than_the_one_bound_into_the_action_is_refused(self):
        h = await self.allowed()
        real = self.helper.request

        async def swapped(value):
            reply = await real(value)
            if value.get('op') == 'prepare':
                reply['action']['stage']['clip_sha256'] = P.sha256(POSTER)
            return reply
        self.helper.request = swapped
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['error'], self.control.messages, self.media.request), (409, 'app_action_expired', {}, None))
        await self.gone()

    async def test_a_clip_larger_than_the_kiosk_proxy_forwards_is_not_staged(self):
        stage = sys.modules['lumenos_apps_stage']
        old, stage.CLIP_MAX = stage.CLIP_MAX, len(MP4) - 1
        self.addCleanup(setattr, stage, 'CLIP_MAX', old)
        h = await self.allowed()
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['error'], self.control.messages, self.media.request), (409, 'app_stage_unavailable', {}, None))
        await self.gone()

    async def test_a_failed_start_or_a_dropped_request_clears_the_stage(self):
        h = await self.allowed()
        self.media.request, self.media.asset = 'other-run', 'chime'
        status, value = await self.post('/owner/apps/boo/actions', self.STAGE, h)
        self.assertEqual((status, value['error'], self.control.messages), (409, 'media_busy', {}))
        await self.gone()
        self.media.request = self.media.asset = None
        # The handler dies while it waits for the receipt (client gone, shutdown): not a refusal, still cleared.
        indicator = self.indicator
        waiting = asyncio.Event()

        async def never(*_a, **_k):
            waiting.set()
            await asyncio.sleep(60)
        old, indicator.wait_card = indicator.wait_card, never
        task = asyncio.create_task(self.post('/owner/apps/boo/actions', self.STAGE, h))
        await asyncio.wait_for(waiting.wait(), 5)
        self.assertEqual((await self.part('clip'))[0], 200)
        handlers = [t for t in asyncio.all_tasks() if 'action' in getattr(t.get_coro(), '__qualname__', '') or 'RequestHandler' in repr(t.get_coro())]
        task.cancel()
        await self.client.close()
        for t in handlers:
            t.cancel()
        await asyncio.gather(task, *handlers, return_exceptions=True)
        indicator.wait_card = old
        await self.settle(lambda: not self.control.messages)
        self.assertIsNone(self.control.app_stage)
        self.assertIsNone(self.media.request)


class HelperReachesMedia(unittest.TestCase):
    """On the device the helper is uid 0 with an empty capability bounding set: no CAP_DAC_OVERRIDE, so it is
    subject to ordinary permissions on lumenos-media's runtime directory and control socket."""
    def unit(self, path):
        values = {}
        for line in (ROOT / path).read_text().splitlines():
            if '=' in line and not line.startswith(('#', '[')):
                key, value = line.split('=', 1)
                values.setdefault(key.strip(), []).append(value.strip())
        return values

    def test_helper_is_in_the_media_group(self):
        helper = self.unit('services/lumenos-control/server/lumenos-control-apps@.service')
        media = self.unit('services/lumenos-media/lumenos-media.service')
        self.assertEqual(helper['CapabilityBoundingSet'], [''], 'no capabilities: DAC applies to uid 0')
        self.assertEqual(media['RuntimeDirectoryMode'], ['0750'])
        groups = ' '.join(helper.get('SupplementaryGroups', [])).split()
        self.assertIn(media['Group'][0], groups, 'without the media group the helper cannot traverse /run/lumenos-media')
        source = (ROOT / 'services/lumenos-media/lumenos-media').read_text()
        self.assertIn('os.chmod(control, 0o660)', source, 'the socket is group-writable, so group membership suffices')
