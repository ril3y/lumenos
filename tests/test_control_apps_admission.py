"""App media admission: decoder admission (PPS, slice headers, access units), overlay PNG decoding, the
sandboxed worker's protocol and units, and how packages and the store use it."""
import array
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/lumenos-control/server'
spec = importlib.util.spec_from_file_location('test_control_apps_shared', ROOT / 'tests/test_control_apps.py')
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)
A, P = T.A, T.P
M, ADM = P.M, P.A
W, H = M.WIDTH, M.HEIGHT


# ---------------------------------------------------------------- bitstream helpers

class Bits:
    def __init__(self):
        self.bits = []

    def u(self, v, n):
        self.bits.extend((v >> (n - 1 - i)) & 1 for i in range(n))
        return self

    def ue(self, v):
        v += 1
        n = v.bit_length()
        self.bits.extend([0] * (n - 1))
        return self.u(v, n)

    def se(self, v):
        return self.ue(2 * v - 1 if v > 0 else -2 * v)

    def nal(self, header, trailing=True, pad=0):
        bits = list(self.bits) + [1, 0, 1, 1] * pad
        if trailing:
            bits.append(1)
        while len(bits) % 8:
            bits.append(0)
        body = bytes(int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))
        out, zeros = bytearray(), 0
        for byte in body:
            if zeros >= 2 and byte <= 3:
                out.append(3)
                zeros = 0
            out.append(byte)
            zeros = zeros + 1 if byte == 0 else 0
        return bytes([header]) + bytes(out)


def demo_parameter_sets():
    data = T.MP4
    at = data.index(b'avcC') + 4
    pos, sets = at + 5, []
    for mask in (0x1f, 0xff):
        count, pos, group = data[pos] & mask, pos + 1, []
        for _ in range(count):
            n = struct.unpack_from('>H', data, pos)[0]
            group.append(data[pos + 2:pos + 2 + n])
            pos += 2 + n
        sets.append(group)
    return sets


def pps(**over):
    f = dict(pps_id=0, sps_id=0, entropy=1, bottom=0, groups=0, l0=4, l1=1, weighted=1, bipred=2, qp=4, qs=0, cqp=0,
             deblock=1, constrained=0, redundant=0, transform8=1, cqp2=0)
    f.update(over)
    b = Bits().ue(f['pps_id']).ue(f['sps_id']).u(f['entropy'], 1).u(f['bottom'], 1).ue(f['groups'])
    b.ue(f['l0'] - 1).ue(f['l1'] - 1).u(f['weighted'], 1).u(f['bipred'], 2).se(f['qp']).se(f['qs']).se(f['cqp'])
    b.u(f['deblock'], 1).u(f['constrained'], 1).u(f['redundant'], 1).u(f['transform8'], 1).u(0, 1).se(f['cqp2'])
    return b.nal(0x68)


def slice_nal(sps, pps_facts, **over):
    f = dict(kind=5, ref_idc=3, first_mb=0, slice_type=7, pps_id=0, frame_num=0, idr_pic_id=0, poc_lsb=0, qp_delta=0,
             deblock_idc=0, alpha=0, beta=0, cabac_init=0, mmco=None, modification=None)
    f.update(over)
    st = f['slice_type'] % 5
    b = Bits().ue(f['first_mb']).ue(f['slice_type']).ue(f['pps_id']).u(f['frame_num'], sps['frame_num_bits'])
    if f['kind'] == 5:
        b.ue(f['idr_pic_id'])
    if sps['poc_type'] == 0:
        b.u(f['poc_lsb'], sps['poc_lsb_bits'])
    if st == 1:
        b.u(1, 1)
    if st in (0, 1):
        b.u(0, 1)  # no override
        for lst in ((0,) if st == 0 else (0, 1)):
            if f['modification'] is not None and lst == 0:
                b.u(1, 1)
                for idc, value in f['modification']:
                    b.ue(idc)
                    if idc != 3:
                        b.ue(value)
            else:
                b.u(0, 1)
    if pps_facts['weighted'] and st == 0:
        b.ue(0).ue(0)
        for _ in range(pps_facts['l0']):
            b.u(0, 1).u(0, 1)
    if f['ref_idc']:
        if f['kind'] == 5:
            b.u(0, 1).u(0, 1)
        elif f['mmco'] is not None:
            b.u(1, 1)
            for op in f['mmco']:
                b.ue(op)
        else:
            b.u(0, 1)
    if pps_facts['entropy'] and st != 2:
        b.ue(f['cabac_init'])
    b.se(f['qp_delta'])
    if pps_facts['deblock_present']:
        b.ue(f['deblock_idc'])
        if f['deblock_idc'] != 1:
            b.se(f['alpha']).se(f['beta'])
    return b.nal((f['ref_idc'] << 5) | f['kind'], pad=40)


def box(kind, body):
    return struct.pack('>I', 8 + len(body)) + kind + body


class Mp4Bounds(unittest.TestCase):
    def test_a_read_past_the_data_is_a_refusal(self):
        data = box(b'ftyp', b'isom\0\0\0\0') + box(b'moov', box(b'mvhd', b'\0\0\0\0'))
        with self.assertRaises(M.MediaError) as caught:
            M.check_mp4(data, 15)
        self.assertEqual(str(caught.exception), 'mp4_truncated')


class DecoderAdmission(unittest.TestCase):
    def setUp(self):
        self.sps, self.pps = demo_parameter_sets()
        self.sps_table, self.pps_table, self.sets = M.parameter_tables(self.sps, self.pps)
        self.facts = self.sps_table[0]
        self.pf = self.pps_table[0]

    def refused(self, reason, fn, *args):
        with self.assertRaises(M.Unqualified) as caught:
            fn(*args)
        self.assertEqual(str(caught.exception), reason)

    def test_qualified_videos_pass_every_access_unit(self):
        calls = []
        real = M.check_access_unit
        M.check_access_unit = lambda *a: calls.append(1) or real(*a)
        try:
            for data in (T.MP4, (ROOT / 'apps/boo/media/face.mp4').read_bytes()):
                calls.clear()
                frames = M.check_mp4(data, 15)[1]
                self.assertEqual(len(calls), frames, 'every sample is admitted as an access unit')
        finally:
            M.check_access_unit = real

    def test_the_qualified_pps_round_trips(self):
        self.assertEqual(M.check_pps(pps(), self.sps_table)['entropy'], 1)
        self.assertEqual(M.check_pps(pps(weighted=0, bipred=0), self.sps_table)['bipred'], 0)

    def test_pps_outside_the_qualified_set(self):
        for reason, over in (('pps_entropy', {'entropy': 0}), ('pps_slice_groups', {'groups': 1}),
                             ('pps_redundant_pic_cnt', {'redundant': 1}), ('pps_id', {'pps_id': M.PPS_ID_MAX + 1}),
                             ('pps_weighted', {'bipred': 1}), ('pps_weighted', {'bipred': 3}),
                             ('pps_sps_unknown', {'sps_id': 9}), ('pps_qp', {'qp': 26}), ('pps_qp', {'cqp': 13})):
            self.refused(reason, M.check_pps, pps(**over), self.sps_table)

    def test_pps_trailing_bits_are_exact(self):
        good = pps()
        self.refused('rbsp_trailing', M.check_pps, good[:-1] + bytes([good[-1] | 0x01]) + b'\x80', self.sps_table)
        self.refused('rbsp_trailing', M.check_pps, good + b'\x00', self.sps_table)

    def test_a_reused_id_must_repeat_the_same_bytes(self):
        M.parameter_tables(self.sps, [pps(), pps()])
        self.refused('pps_id_reused', M.parameter_tables, self.sps, [pps(), pps(constrained=1)])
        self.refused('sps_id_reused', M.parameter_tables, [T.sps(), T.sps(refs=2)], [pps()])

    def test_sps_tail_is_the_qualified_shape(self):
        M.check_sps(T.sps())
        good = T.sps()
        self.refused('rbsp_trailing', M.check_sps, good + b'\x00')
        # Rebuild the VUI tail with each unqualified variant.
        def tail_variant(hrd=0, pic_struct=0, dpb=4, reorder=2):
            b = Bits()
            body = M.rbsp(good[1:])
            bits = []
            for byte in body:
                bits.extend((byte >> (7 - i)) & 1 for i in range(8))
            while bits[-1] == 0:
                bits.pop()
            bits.pop()  # stop bit
            # strip the qualified tail written by T.sps: 3 flags + restriction (1+1+ue0+ue0+ue11+ue11+ue2+ue4)
            tail = Bits().u(0, 1).u(0, 1).u(0, 1).u(1, 1).u(1, 1).ue(0).ue(0).ue(11).ue(11).ue(2).ue(4).bits
            self.assertEqual(bits[-len(tail):], tail)
            b.bits = bits[:-len(tail)]
            b.u(hrd, 1).u(0, 1).u(pic_struct, 1).u(1, 1).u(1, 1).ue(0).ue(0).ue(11).ue(11).ue(reorder).ue(dpb)
            return b.nal(0x67)
        M.check_sps(tail_variant())
        self.refused('sps_hrd', M.check_sps, tail_variant(hrd=1))
        self.refused('sps_pic_struct', M.check_sps, tail_variant(pic_struct=1))
        self.refused('sps_bitstream_restriction', M.check_sps, tail_variant(dpb=5))
        self.refused('sps_bitstream_restriction', M.check_sps, tail_variant(reorder=3, dpb=2))

    def test_qualified_slices_parse(self):
        idr = M.check_slice(slice_nal(self.facts, self.pf), self.sps_table, self.pps_table)
        self.assertTrue(idr['idr'])
        p = M.check_slice(slice_nal(self.facts, self.pf, kind=1, slice_type=5, frame_num=1, poc_lsb=2), self.sps_table, self.pps_table)
        self.assertFalse(p['idr'])
        b = slice_nal(self.facts, self.pf, kind=1, ref_idc=0, slice_type=6, frame_num=2, poc_lsb=4)
        self.assertEqual(M.check_slice(b, self.sps_table, self.pps_table)['ref_idc'], 0)
        mod = slice_nal(self.facts, self.pf, kind=1, slice_type=5, frame_num=1, modification=[(0, 1), (3, 0)])
        M.check_slice(mod, self.sps_table, self.pps_table)
        M.check_slice(slice_nal(self.facts, self.pf, kind=1, slice_type=5, mmco=[1, 0, 0]), self.sps_table, self.pps_table)

    def test_slices_outside_the_qualified_set(self):
        cases = (('slice_type', {'kind': 1, 'slice_type': 3}), ('slice_type', {'kind': 1, 'slice_type': 9}),
                 ('slice_idr_not_intra', {'slice_type': 5}), ('slice_pps_unknown', {'pps_id': 2}),
                 ('slice_qp', {'qp_delta': 30}), ('slice_deblocking', {'deblock_idc': 1}),
                 ('slice_deblocking', {'alpha': 7}), ('slice_first_mb', {'first_mb': M.FRAME_MBS}),
                 ('slice_idr_unreferenced', {'ref_idc': 0}), ('slice_cabac_init', {'kind': 1, 'slice_type': 5, 'cabac_init': 3}),
                 ('slice_ref_list_modification', {'kind': 1, 'slice_type': 5, 'modification': [(4, 0)]}),
                 ('slice_mmco', {'kind': 1, 'slice_type': 5, 'mmco': [7]}))
        for reason, over in cases:
            self.refused(reason, M.check_slice, slice_nal(self.facts, self.pf, **over), self.sps_table, self.pps_table)

    def test_endless_reference_list_modification_is_refused(self):
        loop = [(0, 0)] * (self.pf['l0'] + 2)
        self.refused('slice_ref_list_modification', M.check_slice,
                     slice_nal(self.facts, self.pf, kind=1, slice_type=5, modification=loop), self.sps_table, self.pps_table)

    def test_access_units(self):
        idr = slice_nal(self.facts, self.pf)
        tables = (self.sps_table, self.pps_table, self.sets)
        M.check_access_unit([self.sps[0], self.pps[0], idr], *tables)
        second = slice_nal(self.facts, self.pf, first_mb=4000)
        M.check_access_unit([idr, second], *tables)
        self.refused('nal_type_2', M.check_access_unit, [idr, b'\x22\x00'], *tables)
        self.refused('nal_type_20', M.check_access_unit, [idr, b'\x74\x00'], *tables)
        self.refused('inband_parameter_set_changed', M.check_access_unit, [pps(qp=3), idr], *tables)
        self.refused('access_unit_without_slice', M.check_access_unit, [self.sps[0]], *tables)
        self.refused('access_unit_first_mb', M.check_access_unit, [second], *tables)
        self.refused('access_unit_slice_order', M.check_access_unit, [idr, idr], *tables)
        mixed = slice_nal(self.facts, self.pf, first_mb=4000, idr_pic_id=1)
        self.refused('access_unit_mixed', M.check_access_unit, [idr, mixed], *tables)
        self.refused('sei_size', M.check_access_unit, [idr, b'\x06' + bytes(M.SEI_MAX)], *tables)
        p_ref = slice_nal(self.facts, self.pf, kind=1, slice_type=5, frame_num=1)
        p_unref = slice_nal(self.facts, self.pf, kind=1, ref_idc=0, slice_type=5, frame_num=1, first_mb=4000)
        self.refused('access_unit_mixed', M.check_access_unit, [p_ref, p_unref], *tables)

    def test_a_truncated_header_is_unqualified_not_a_crash(self):
        cut = slice_nal(self.facts, self.pf)[:3]
        with self.assertRaises(M.MediaError):
            M.check_access_unit([cut], self.sps_table, self.pps_table, self.sets)
        with self.assertRaises(M.Unqualified):
            M.annexb_sample(struct.pack('>I', len(cut)) + cut, 4, self.sps, self.pps, True,
                            (self.sps_table, self.pps_table, self.sets))


# ---------------------------------------------------------------- overlay PNG

def canvas(fill=b'\0\0\0\0'):
    return bytearray(fill * (W * H))


def png(rows, ihdr=None, filters=None, extra=(), level=6, trailing=b''):
    raw = bytearray()
    for y in range(H):
        raw += bytes([filters[y] if filters else 0]) + bytes(rows[y * W * 4:(y + 1) * W * 4])
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    header = ihdr or struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0)
    body = [chunk(b'IHDR', header)] + [chunk(k, b) for k, b in extra if k == b'tEXt']
    body.append(chunk(b'IDAT', zlib.compress(bytes(raw), level)))
    body += [chunk(k, b) for k, b in extra if k != b'tEXt']
    return M.PNG_SIGNATURE + b''.join(body) + chunk(b'IEND', b'') + trailing


class Overlay(unittest.TestCase):
    def refused(self, reason, data):
        with self.assertRaises(M.MediaError) as caught:
            M.decode_overlay(data)
        self.assertEqual(str(caught.exception), reason)

    def test_premultiplied_bgra_with_the_protected_rect_cleared(self):
        rgba = canvas()
        samples = {(10, 10): (200, 100, 50, 255), (11, 10): (200, 100, 50, 128), (12, 10): (255, 255, 255, 1),
                   (13, 10): (9, 9, 9, 0), (540, M.PROTECTED_RECT[1]): (255, 0, 0, 255), (5, H - 1): (1, 2, 3, 255),
                   (5, M.PROTECTED_RECT[1] - 1): (1, 2, 3, 255)}
        for (x, y), px in samples.items():
            rgba[(y * W + x) * 4:(y * W + x) * 4 + 4] = bytes(px)
        out = M.decode_overlay(M.encode_overlay(bytes(rgba)))
        self.assertEqual(len(out), W * H * 4)
        def at(x, y):
            return tuple(out[(y * W + x) * 4:(y * W + x) * 4 + 4])
        self.assertEqual(at(10, 10), (50, 100, 200, 255))
        self.assertEqual(at(11, 10), ((50 * 128 + 127) // 255, (100 * 128 + 127) // 255, (200 * 128 + 127) // 255, 128))
        self.assertEqual(at(12, 10), (1, 1, 1, 1))
        self.assertEqual(at(13, 10), (0, 0, 0, 0), 'clear pixels carry no colour')
        self.assertEqual(at(540, M.PROTECTED_RECT[1]), (0, 0, 0, 0), 'protected rect cleared')
        self.assertEqual(at(5, H - 1), (0, 0, 0, 0))
        self.assertEqual(at(5, M.PROTECTED_RECT[1] - 1), (3, 2, 1, 255), 'just above the rect is kept')

    def test_up_filter_rows_decode(self):
        rgba = canvas(b'\x10\x20\x30\xff')
        filters = [0] + [2] * (H - 1)
        raw_rows = bytearray(rgba)
        for y in range(H - 1, 0, -1):  # Up-filter in place: row - previous row
            for i in range(W * 4):
                raw_rows[y * W * 4 + i] = (rgba[y * W * 4 + i] - rgba[(y - 1) * W * 4 + i]) & 0xff
            if y > 20:
                raw_rows[y * W * 4:(y + 1) * W * 4] = bytes(W * 4)  # identical rows filter to zeros
        out = M.decode_overlay(png(raw_rows, filters=filters))
        self.assertEqual(tuple(out[(100 * W + 7) * 4:(100 * W + 7) * 4 + 4]), (0x30, 0x20, 0x10, 0xff))

    def test_refusals(self):
        rgba = canvas()
        good = png(rgba)
        M.decode_overlay(good)
        self.refused('overlay_not_png', b'GIF89a' + good[6:])
        self.refused('overlay_size', png(rgba[:(W - 1) * H * 4], ihdr=struct.pack('>IIBBBBB', W - 1, H, 8, 6, 0, 0, 0)))
        self.refused('overlay_format', png(rgba, ihdr=struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 1)))
        self.refused('overlay_format', png(rgba, ihdr=struct.pack('>IIBBBBB', W, H, 16, 6, 0, 0, 0)))
        self.refused('overlay_filter', png(rgba, filters=[0, 4] + [0] * (H - 2)))
        self.refused('overlay_filter', png(rgba, filters=[1] + [0] * (H - 1)))
        self.refused('overlay_crc', good[:40] + bytes([good[40] ^ 1]) + good[41:])
        self.refused('overlay_trailing_bytes', png(rgba, trailing=b'x'))
        self.refused('overlay_critical_chunk', png(rgba, extra=[(b'PLTE', b'\0\0\0')]))
        self.refused('overlay_truncated', good[:-5])
        self.refused('overlay_ihdr', M.PNG_SIGNATURE + good[33:])
        M.decode_overlay(png(rgba, extra=[(b'tEXt', b'k\0v')]))  # ancillary before IDAT is skipped

    def test_inflate_is_bounded(self):
        rgba = canvas()
        bomb = bytearray(png(rgba))
        # Recompress with one extra row of output: more than the declared image may never be produced.
        raw = b''.join(b'\0' + bytes(W * 4) for _ in range(H + 1))
        idat = zlib.compress(raw, 9)
        def chunk(kind, body):
            return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
        data = M.PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0)) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')
        self.refused('overlay_inflate_size', data)
        short = zlib.compress(b''.join(b'\0' + bytes(W * 4) for _ in range(H - 1)), 9)
        data = M.PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0)) + chunk(b'IDAT', short) + chunk(b'IEND', b'')
        self.refused('overlay_inflate_size', data)
        del bomb
        broken = M.PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0)) + chunk(b'IDAT', b'\x78\x9c\xff\xff\xff') + chunk(b'IEND', b'')
        self.refused('overlay_inflate', broken)


# ---------------------------------------------------------------- worker protocol

def spawn():
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with child:
        proc = subprocess.Popen([sys.executable, '-I', str(BASE / 'apps_admission.py')], stdin=child,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    parent.settimeout(60)
    return parent, proc


class Worker(unittest.TestCase):
    def raw(self, header, fds):
        sock, proc = spawn()
        with sock:
            anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', fds))] if fds else []
            sock.sendmsg([header], anc)
            reply = json.loads(sock.recv(ADM.HEADER_MAX))
        proc.wait(30)
        proc.stderr.close()
        return reply

    def test_video_and_overlay_through_the_process(self):
        procs = []
        def connect():
            sock, proc = spawn()
            procs.append(proc)
            return sock
        client = ADM.SocketAdmission(connect=connect)
        seconds, frames, stream = client.video(T.MP4, 15)
        self.assertEqual((seconds, frames, stream), M.check_mp4(T.MP4, 15))
        argb = client.overlay(M.encode_overlay(bytes(canvas(b'\x01\x02\x03\xff'))))
        self.assertEqual(argb[:4], b'\x03\x02\x01\xff')
        with self.assertRaises(M.Unqualified) as caught:
            client.overlay(png(canvas(), filters=[4] * H))
        self.assertEqual(str(caught.exception), 'overlay_filter')
        with self.assertRaises(M.Unqualified):  # malformed deflate is a verdict, not a worker failure
            client.overlay(M.PNG_SIGNATURE + png(canvas())[8:33] + struct.pack('>I', 3) + b'IDAT' + b'\xff\xff\xff'
                           + struct.pack('>I', zlib.crc32(b'IDAT\xff\xff\xff')) + png(canvas())[-12:])
        with self.assertRaises(M.MediaError) as caught:
            client.video(box(b'ftyp', b'isom\0\0\0\0') + box(b'moov', box(b'mvhd', b'\0\0\0\0')), 15)
        self.assertEqual(str(caught.exception), 'mp4_truncated')
        with self.assertRaises(M.MediaError) as caught:
            client.video(T.MP4, 0.5)
        self.assertNotIsInstance(caught.exception, M.Unqualified)
        self.assertEqual(str(caught.exception), 'video_too_long')
        for proc in procs:
            self.assertEqual(proc.wait(30), 0)
            proc.stderr.close()

    def test_input_must_be_a_sealed_memfd(self):
        fd = os.memfd_create('unsealed', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        try:
            os.write(fd, T.MP4)
            reply = self.raw(b'{"op":"video","max_seconds":15}', [fd])
        finally:
            os.close(fd)
        self.assertEqual(reply, {'ok': False, 'error': 'admission_input_not_sealed', 'unqualified': False})
        r, w = os.pipe()
        try:
            reply = self.raw(b'{"op":"overlay"}', [r])
        finally:
            os.close(r)
            os.close(w)
        self.assertEqual(reply['error'], 'admission_input_not_sealed')

    def test_request_shape(self):
        fd = ADM.sealed_memfd(b'x')
        try:
            for header, fds in ((b'{"op":"video","max_seconds":15}', []), (b'{"op":"video","max_seconds":15}', [fd, fd]),
                                (b'{"op":"exec"}', [fd]), (b'{"op":"overlay","path":"/etc/shadow"}', [fd]),
                                (b'{"op":"video","max_seconds":999}', [fd]), (b'not json', [fd]), (b'[]', [fd])):
                self.assertEqual(self.raw(header, fds)['error'], 'admission_request', header)
        finally:
            os.close(fd)

    def test_sealed_memfd_cannot_be_changed(self):
        fd = ADM.sealed_memfd(b'abc')
        try:
            self.assertEqual(fcntl.fcntl(fd, ADM.F_GET_SEALS) & ADM.SEALS, ADM.SEALS)
            with self.assertRaises(PermissionError):
                os.write(fd, b'z')
        finally:
            os.close(fd)

    def test_a_broken_or_lying_worker_is_unavailable_not_a_verdict(self):
        def peer(script):
            def connect():
                a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                a.settimeout(5)
                def answer():
                    with b:
                        _, anc, _, _ = b.recvmsg(ADM.HEADER_MAX, socket.CMSG_SPACE(4))
                        for _, _, data in anc:
                            os.close(int.from_bytes(data[:4], sys.byteorder))
                        for packet in script:
                            b.send(packet)
                threading.Thread(target=answer, daemon=True).start()
                return a
            return ADM.SocketAdmission(connect=connect)
        ok = lambda n, s, f: b'{"ok":true,"bytes":%d,"seconds":%s,"frames":%d}' % (n, s, f)
        cases = ([b'garbage'], [b'{"ok":true,"bytes":%d}' % (M.STREAM_MAX + 1)], [b'{"ok":true,"bytes":10}', b'short'],
                 [ok(3, b'0.1', 6), b'toolong'], [b'{"ok":false,"error":""}'], [],
                 [ok(1, b'5', 0), b'x'], [ok(1, b'99', 5940), b'x'], [ok(1, b'5', 7), b'x'], [ok(0, b'0.1', 6)],
                 [ok(1, b'0.1', 6, ) [:-1] + b',"extra":1}', b'x'],
                 [b'{"ok":false,"error":"video_size"}'], [b'{"ok":false,"error":"video_size","unqualified":"yes"}'],
                 [b'{"ok":false,"error":"Video Size","unqualified":false}'],
                 [ok(ADM.CHUNK, b'0.1', 6), b'z' * (ADM.CHUNK + 1)],
                 [b'{"ok":true,"bytes":1,"seconds":1' + b'0' * 400 + b',"frames":6}', b'x'],
                 [b'{"ok":true,"bytes":1,"seconds":0.1,"frames":1' + b'0' * 400 + b'}', b'x'],
                 [b'{"ok":true,"bytes":1,"seconds":1e400,"frames":6}', b'x'])
        # The truncated CHUNK+1 packet is the reviewer's case: never accepted as a CHUNK-byte prefix.
        for script in cases:
            with self.assertRaises(ADM.AdmissionUnavailable, msg=script):
                peer(script).video(T.MP4, 15)
        with self.assertRaises(ADM.AdmissionUnavailable):
            peer([b'{"ok":true,"bytes":4}', b'abcd']).overlay(M.encode_overlay(bytes(canvas())))
        with self.assertRaises(ADM.AdmissionUnavailable):
            ADM.SocketAdmission(path='/nonexistent/admission.sock').video(T.MP4, 15)
        with self.assertRaises(ADM.AdmissionUnavailable):
            peer([b'{"ok":true,"bytes":4,"extra":1}', b'abcd']).overlay(M.encode_overlay(bytes(canvas())))
        good = peer([b'{"ok":false,"error":"video_size","unqualified":false}'])
        with self.assertRaises(M.MediaError) as caught:
            good.video(T.MP4, 15)
        self.assertNotIsInstance(caught.exception, ADM.AdmissionUnavailable)

    def test_a_descriptor_in_a_reply_is_closed_and_refused(self):
        r, w = os.pipe()
        os.close(w)
        def connect():
            a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            def answer():
                with b:
                    _, anc, _, _ = b.recvmsg(ADM.HEADER_MAX, socket.CMSG_SPACE(4))
                    for _, _, data in anc:
                        os.close(int.from_bytes(data[:4], sys.byteorder))
                    b.sendmsg([b'{"ok":false,"error":"video_size","unqualified":false}'],
                              [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', [r]))])
            threading.Thread(target=answer, daemon=True).start()
            return a
        before = len(os.listdir('/proc/self/fd'))
        with self.assertRaises(ADM.AdmissionUnavailable):
            ADM.SocketAdmission(connect=connect).video(T.MP4, 15)
        os.close(r)
        self.assertLessEqual(len(os.listdir('/proc/self/fd')), before - 1, 'the received descriptor was closed')

    def test_one_deadline_for_the_whole_exchange(self):
        def connect():
            a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            def answer():
                with b:
                    _, anc, _, _ = b.recvmsg(ADM.HEADER_MAX, socket.CMSG_SPACE(4))
                    for _, _, data in anc:
                        os.close(int.from_bytes(data[:4], sys.byteorder))
                    b.send(b'{"ok":true,"bytes":3,"seconds":0.1,"frames":6}')
                    for byte in b'abc':  # each packet inside a per-packet timeout, all of them past the deadline
                        time.sleep(0.6)
                        try:
                            b.send(bytes([byte]))
                        except OSError:
                            return
            threading.Thread(target=answer, daemon=True).start()
            return a
        with self.assertRaises(ADM.AdmissionUnavailable):
            ADM.SocketAdmission(connect=connect, timeout=1).video(T.MP4, 15)

    def test_oversized_input_never_leaves_the_helper(self):
        sent = []
        client = ADM.SocketAdmission(connect=lambda: sent.append(1))
        with self.assertRaises(M.MediaError):
            client.overlay(bytes(M.OVERLAY_MAX + 1))
        self.assertEqual(sent, [])


# ---------------------------------------------------------------- package and store

class Packages(T.Keys):
    def overlay_manifest(self, **row):
        m = T.manifest()
        m['media']['bundled'].append(dict({'id': 'boo-text', 'kind': 'overlay', 'file': 'media/boo-text.png', 'title': 'BOO'}, **row))
        return m

    def test_overlay_media_rules(self):
        cases = (self.overlay_manifest(poster='media/face.webp'), self.overlay_manifest(seconds=2),
                 self.overlay_manifest(file='media/boo-text.webp'), self.overlay_manifest(kind=['overlay']),
                 self.overlay_manifest(kind={'overlay': 1}))
        for m in cases:
            with self.assertRaises(P.PackageError) as caught:
                P.parse_manifest(json.dumps(m).encode())
            self.assertEqual(str(caught.exception), 'app_media_invalid')
        m = self.overlay_manifest()
        m['capabilities'] = [c for c in m['capabilities'] if c != 'display:stage']
        m['limits'].pop('stageMaxS', None)
        with self.assertRaises(P.PackageError):
            P.parse_manifest(json.dumps(m).encode())

    def test_admission_outcomes_map_to_package_codes(self):
        class Stub:
            def __init__(self, exc):
                self.exc = exc
            def video(self, data, max_seconds):
                raise self.exc
            overlay = video
        for exc, code in ((M.Unqualified('pps_entropy'), 'app_media_unqualified:face:pps_entropy'),
                          (M.MediaError('video_size'), 'app_media_refused:face:video_size'),
                          (ADM.AdmissionUnavailable('admission_unavailable'), 'app_admission_unavailable')):
            with self.assertRaises(P.PackageError) as caught:
                P.admit(self.good, self.pub, 'lumenos', admission=Stub(exc))
            self.assertEqual(str(caught.exception), code)


class StoreOverlay(T.StoreCase):
    def test_an_overlay_is_admitted_stored_and_never_playable(self):
        rgba = canvas()
        rgba[0:4] = b'\xff\x00\x00\x80'
        overlay = M.encode_overlay(bytes(rgba))
        m = Packages.overlay_manifest(self)
        blob = T.package(self.pub_key, m=m, payload={'media/creak.wav': T.WAV, 'media/face.mp4': T.MP4,
                                                    'media/face.webp': T.POSTER, 'media/boo-text.png': overlay})
        self.publish(blob, revision=2)
        self.store.refresh()
        app = self.store.install('boo')
        state = self.store.state()['installs']['boo']
        base = self.root / 'installed' / 'boo' / state['digest']
        stream = (base / 'stream/boo-text.argb').read_bytes()
        self.assertEqual(stream, M.decode_overlay(overlay))
        self.assertEqual(state['media']['boo-text']['stream_sha256'], __import__('hashlib').sha256(stream).hexdigest())
        self.store.consent('boo', app['grant_revision'])
        row = self.store.status()['installs'][0]
        self.assertNotIn('boo-text', [x['id'] for x in row['media']])
        registry = json.loads((self.root / 'media.json').read_text())['assets']
        self.assertFalse([k for k in registry if 'boo-text' in k] or [k for k in registry if 'boo_text' in k])
        self.refused('app_media_unknown', self.store.prepare, 'boo', {'media': 'boo-text', 'surface': 'stage'}, T.SESSION)
        self.refused('app_media_unknown', self.store.media_file, 'boo', 'boo-text', 'clip')

    def test_the_default_store_admits_through_the_worker_socket(self):
        store = A.Store(root=self.root)
        self.assertIsInstance(store.admission, ADM.SocketAdmission)
        self.assertEqual(store.admission.path, '/run/lumenos-apps-admission.sock')


class AdmissionRoutes(T.Routes):
    """The owner route over a store whose admission worker cannot be reached."""
    async def test_install_without_the_worker_is_503_and_installs_nothing(self):
        self.store.admission = ADM.SocketAdmission(path='/nonexistent/lumenos-apps-admission.sock')
        h = await self.login()
        await self.post('/owner/apps/store/refresh', {}, h)
        status, value = await self.post('/owner/apps/store/install', {'id': 'boo'}, h)
        self.assertEqual((status, value['error']), (503, 'app_admission_unavailable'))
        self.assertEqual(self.store.status()['installs'], [])


for _name in dir(T.Routes):  # only the test above runs here; T.Routes' own tests run in test_control_apps
    if _name.startswith('test'):
        setattr(AdmissionRoutes, _name, None)


# ---------------------------------------------------------------- units and install

def unit(path):
    values = {}
    for line in (BASE / path).read_text().splitlines():
        if '=' in line and not line.startswith(('#', '[')):
            key, value = line.split('=', 1)
            values.setdefault(key.strip(), []).append(value.strip())
    return values


class Units(unittest.TestCase):
    def test_worker_sandbox(self):
        svc = unit('lumenos-apps-admission@.service')
        for key, value in (('DynamicUser', 'yes'), ('PrivateNetwork', 'yes'), ('NoNewPrivileges', 'yes'),
                           ('CapabilityBoundingSet', ''), ('RestrictAddressFamilies', 'AF_UNIX'), ('StandardInput', 'socket'),
                           ('ProtectSystem', 'strict'), ('IPAddressDeny', 'any'), ('MemorySwapMax', '0')):
            self.assertEqual(svc.get(key), [value], key)
        self.assertNotIn('SupplementaryGroups', svc, 'no inherited groups (no mirror group)')
        self.assertNotIn('User', svc)
        self.assertNotIn('Group', svc)
        self.assertIn('MemoryMax', svc)
        self.assertIn('CPUQuota', svc)
        self.assertIn('RuntimeMaxSec', svc)
        self.assertEqual(svc['ExecStart'], ['/usr/bin/python3 -I /usr/local/lib/lumenos-control/apps_admission.py'])

    def test_socket_is_root_only(self):
        sock = unit('lumenos-apps-admission.socket')
        self.assertEqual(sock['ListenSequentialPacket'], [ADM.SOCKET])
        self.assertEqual((sock['SocketUser'], sock['SocketGroup'], sock['SocketMode'], sock['Accept']),
                         (['root'], ['root'], ['0600'], ['yes']))

    def test_installed_and_enabled(self):
        stage = (BASE / 'stage-control.py').read_text()
        for name in ('apps_admission.py', 'lumenos-apps-admission.socket', 'lumenos-apps-admission@.service'):
            self.assertIn("'%s'" % name, stage)
        links = (ROOT / 'image/prepare-control.py').read_text()
        self.assertIn("sockets.target.wants/lumenos-apps-admission.socket':'../lumenos-apps-admission.socket'", links)
        helper = unit('lumenos-control-apps@.service')
        self.assertIn('lumenos-apps-admission.socket', helper.get('Wants', []))


if __name__ == '__main__':
    unittest.main()
