"""App media admission: pure-Python, bounded structural checks of package media. Nothing here
decodes pixels or audio samples; it parses containers and H.264 parameter sets only.

  audio  RIFF/WAVE PCM s16le, 1-2 channels, 44100/48000 Hz
  video  non-fragmented MP4 with exactly one avc1 track in the media-v1 qualified profile:
         High@4.2, 1080x1920, 8-bit 4:2:0, progressive, 60/1 CFR, SAR 1:1, BT.601 limited
         (primaries/transfer/matrix smpte170m, full_range 0). Every SPS (avcC and in-band) is
         checked. The Annex-B stream the GC520 player reads is derived here by stream copy.
  poster WebP or JPEG by magic and size only; never decoded on the device.

Every refusal is MediaError('<reason>'); callers prefix it with the media id.
"""
import bisect
import struct

FPS = 60
WIDTH, HEIGHT = 1080, 1920
CODED_MBS_W, CODED_MBS_H = 68, 120  # 1088x1920 coded
STREAM_MAX = 64 * 1024 * 1024
POSTER_MAX = 512 * 1024
VIDEO_MAX = 64 * 1024 * 1024
AUDIO_MAX = 16 * 1024 * 1024
START = b'\x00\x00\x00\x01'


class MediaError(Exception):
    pass


def need(test, reason):
    if not test:
        raise MediaError(reason)


# ---------------------------------------------------------------- audio

def wav_seconds(data):
    """Seconds of a strict PCM s16le WAV, or MediaError."""
    need(isinstance(data, bytes) and 44 <= len(data) <= AUDIO_MAX, 'audio_size')
    need(data[:4] == b'RIFF' and data[8:12] == b'WAVE', 'audio_not_wav')
    need(struct.unpack_from('<I', data, 4)[0] + 8 == len(data), 'audio_riff_length')
    pos, fmt, payload = 12, None, None
    while pos < len(data):
        need(pos + 8 <= len(data), 'audio_chunk_truncated')
        cid, size = data[pos:pos + 4], struct.unpack_from('<I', data, pos + 4)[0]
        body = pos + 8
        need(body + size <= len(data), 'audio_chunk_truncated')
        if cid == b'fmt ':
            need(fmt is None and size == 16, 'audio_format')
            fmt = struct.unpack_from('<HHIIHH', data, body)
        elif cid == b'data':
            need(payload is None and fmt is not None, 'audio_chunk_order')
            payload = size
        else:
            need(cid in (b'LIST', b'fact') and payload is None, 'audio_chunk_refused')
        pos = body + size + (size & 1)
    need(fmt is not None and payload is not None, 'audio_chunk_missing')
    tag, channels, rate, byte_rate, align, bits = fmt
    need(tag == 1 and bits == 16 and channels in (1, 2) and rate in (44100, 48000), 'audio_format')
    need(align == channels * 2 and byte_rate == rate * align, 'audio_format')
    need(payload > 0 and payload % align == 0, 'audio_data_length')
    return payload / byte_rate


# ---------------------------------------------------------------- poster

def check_poster(data):
    """Structural WebP (VP8/VP8L/VP8X) or baseline/progressive JPEG check with bounded
    dimensions. Never decodes pixels: the owner's browser is the only decoder."""
    need(isinstance(data, bytes) and 32 <= len(data) <= POSTER_MAX, 'poster_size')
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        need(struct.unpack_from('<I', data, 4)[0] + 8 == len(data), 'poster_format')
        chunks, pos = [], 12
        while pos < len(data):  # every chunk, to the exact end of the file
            need(pos + 8 <= len(data), 'poster_format')
            kind, size = data[pos:pos + 4], struct.unpack_from('<I', data, pos + 4)[0]
            need(pos + 8 + size <= len(data) and len(chunks) < 16, 'poster_format')
            chunks.append((kind, data[pos + 8:pos + 8 + size]))
            pos += 8 + size + (size & 1)
        need(pos == len(data) and chunks, 'poster_format')
        kinds = [k for k, _ in chunks]
        need(not {b'ANIM', b'ANMF'} & set(kinds), 'poster_animated')
        images = [(k, b) for k, b in chunks if k in (b'VP8 ', b'VP8L')]
        need(len(images) == 1, 'poster_format')
        kind, body = images[0]
        if kind == b'VP8 ':
            need(len(body) >= 10 and not body[0] & 1 and body[3:6] == b'\x9d\x01\x2a', 'poster_format')
            w, h = struct.unpack_from('<HH', body, 6)
            w, h = w & 0x3fff, h & 0x3fff
        else:
            need(len(body) >= 5 and body[0] == 0x2f, 'poster_format')
            bits = int.from_bytes(body[1:5], 'little')
            w, h = (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1
        if kinds[0] == b'VP8X':
            x = chunks[0][1]
            need(len(x) >= 10 and not x[0] & 0x02, 'poster_animated')
            canvas = (int.from_bytes(x[4:7], 'little') + 1, int.from_bytes(x[7:10], 'little') + 1)
            need(canvas == (w, h), 'poster_format')
        else:
            need(len(chunks) == 1, 'poster_format')  # simple format: the image chunk only
        need(0 < w <= WIDTH and 0 < h <= HEIGHT, 'poster_dimensions')
        return 'image/webp'
    need(data[:2] == b'\xff\xd8' and data[-2:] == b'\xff\xd9', 'poster_format')
    pos, size_seen = 2, None
    while pos + 4 <= len(data):
        need(data[pos] == 0xff, 'poster_format')
        marker = data[pos + 1]
        if marker == 0xd8 or 0xd0 <= marker <= 0xd7 or marker == 0x01:
            raise MediaError('poster_format')
        length = struct.unpack_from('>H', data, pos + 2)[0]
        need(length >= 2 and pos + 2 + length <= len(data), 'poster_format')
        if marker in (0xc0, 0xc1, 0xc2):
            need(length >= 8, 'poster_format')
            h, w = struct.unpack_from('>HH', data, pos + 5)
            size_seen = (w, h)
        if marker == 0xda:
            break
        pos += 2 + length
    need(size_seen is not None and 0 < size_seen[0] <= WIDTH and 0 < size_seen[1] <= HEIGHT, 'poster_dimensions')
    return 'image/jpeg'


def scaled_wav(data, gain):
    """The same WAV with every s16 sample scaled by gain (0 < gain <= 1): the app's granted
    output ceiling, enforced on the bytes the player gets."""
    need(0 < gain <= 1, 'audio_gain')
    wav_seconds(data)
    pos = 12
    while True:
        cid, size = data[pos:pos + 4], struct.unpack_from('<I', data, pos + 4)[0]
        if cid == b'data':
            break
        pos += 8 + size + (size & 1)
    start, end = pos + 8, pos + 8 + size
    samples = memoryview(data[start:end]).cast('h')
    scaled = array_scale(samples, gain)
    return data[:start] + scaled + data[end:]


def array_scale(samples, gain):
    import array
    out = array.array('h', (int(round(s * gain)) for s in samples))
    if out.itemsize != 2:
        raise MediaError('audio_platform')
    if __import__('sys').byteorder != 'little':
        out.byteswap()
    return out.tobytes()


# ---------------------------------------------------------------- H.264 parameter sets

class Bits:
    def __init__(self, rbsp):
        self.data, self.pos = rbsp, 0

    def u(self, n):
        value = 0
        for _ in range(n):
            byte = self.pos >> 3
            need(byte < len(self.data), 'sps_truncated')
            value = (value << 1) | ((self.data[byte] >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return value

    def ue(self):
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
            need(zeros <= 31, 'sps_exp_golomb')
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self):
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


def rbsp(nal):
    """Strip emulation-prevention bytes (00 00 03 -> 00 00)."""
    out, zeros = bytearray(), 0
    for b in nal:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def _scaling_list(bits, size):
    last = nxt = 8
    for _ in range(size):
        if nxt:
            delta = bits.se()
            need(-128 <= delta <= 127, 'sps_scaling_list')
            nxt = (last + delta + 256) % 256
        last = nxt or last


def check_sps(nal):
    """Raise unless this SPS NAL is the qualified profile; return its parsed facts."""
    need(len(nal) >= 4 and nal[0] & 0x1f == 7 and not nal[0] & 0x80, 'sps_header')
    b = Bits(rbsp(nal[1:]))
    profile, _constraints, level = b.u(8), b.u(8), b.u(8)
    need(profile == 100, 'video_profile_not_high')
    need(level == 42, 'video_level_not_4_2')
    need(b.ue() <= 31, 'sps_id')
    need(b.ue() == 1, 'video_chroma_not_420')
    need(b.ue() == 0 and b.ue() == 0, 'video_not_8_bit')
    b.u(1)  # qpprime_y_zero_transform_bypass
    if b.u(1):
        for i in range(8):
            if b.u(1):
                _scaling_list(b, 16 if i < 6 else 64)
    need(b.ue() <= 12, 'sps_frame_num')
    poc = b.ue()
    need(poc <= 2, 'sps_poc_type')
    if poc == 0:
        need(b.ue() <= 12, 'sps_poc_lsb')
    elif poc == 1:
        b.u(1); b.se(); b.se()
        cycle = b.ue()
        need(cycle <= 255, 'sps_poc_cycle')
        for _ in range(cycle):
            b.se()
    refs = b.ue()
    # Level 4.2 MaxDpbMbs 34816 over 8160 macroblocks per 1088x1920 frame: at most 4 frames.
    need(refs <= 4, 'video_dpb_exceeds_level')
    b.u(1)
    need(b.ue() + 1 == CODED_MBS_W and b.ue() + 1 == CODED_MBS_H, 'video_coded_size')
    need(b.u(1) == 1, 'video_not_progressive')  # frame_mbs_only_flag
    b.u(1)  # direct_8x8_inference
    crop = (b.ue(), b.ue(), b.ue(), b.ue()) if b.u(1) else (0, 0, 0, 0)
    # 4:2:0 crop units are 2 luma samples: exactly 1088 -> 1080 on the right, nothing else.
    need(crop == (0, (CODED_MBS_W * 16 - WIDTH) // 2, 0, (CODED_MBS_H * 16 - HEIGHT) // 2), 'video_crop')
    width = CODED_MBS_W * 16 - 2 * (crop[0] + crop[1])
    height = CODED_MBS_H * 16 - 2 * (crop[2] + crop[3])
    need((width, height) == (WIDTH, HEIGHT), 'video_size')
    need(b.u(1) == 1, 'video_vui_missing')
    if b.u(1):  # aspect_ratio_info_present
        idc = b.u(8)
        need(idc == 1 or (idc == 255 and b.u(16) == b.u(16) != 0), 'video_sar')
    if b.u(1):  # overscan_info_present
        b.u(1)
    need(b.u(1) == 1, 'video_colour_unspecified')  # video_signal_type_present
    b.u(3)
    need(b.u(1) == 0, 'video_full_range')
    need(b.u(1) == 1, 'video_colour_unspecified')  # colour_description_present
    need((b.u(8), b.u(8), b.u(8)) == (6, 6, 6), 'video_colour_not_bt601')
    if b.u(1):  # chroma_loc_info_present
        b.ue(); b.ue()
    need(b.u(1) == 1, 'video_timing_missing')
    # x264 writes fixed_frame_rate_flag=0; constant timing is enforced on the stts table.
    units, scale = b.u(32), b.u(32)
    need(units > 0 and scale == 2 * units * FPS, 'video_frame_rate')
    return {'profile': profile, 'level': level, 'width': width, 'height': height}


# ---------------------------------------------------------------- MP4

CONTAINERS = {b'moov', b'trak', b'mdia', b'minf', b'stbl', b'dinf', b'edts'}


def boxes(data, start, end):
    """Yield (type, body_start, body_end) for the boxes in data[start:end]."""
    pos = start
    while pos < end:
        need(pos + 8 <= end, 'mp4_box_truncated')
        size, kind = struct.unpack_from('>I4s', data, pos)
        head = 8
        if size == 1:
            need(pos + 16 <= end, 'mp4_box_truncated')
            size, head = struct.unpack_from('>Q', data, pos + 8)[0], 16
        need(size >= head and pos + size <= end, 'mp4_box_size')
        yield kind, pos + head, pos + size
        pos += size


def children(data, start, end, allowed):
    out = {}
    for kind, s, e in boxes(data, start, end):
        need(kind in allowed, 'mp4_box_refused:' + kind.decode('latin-1'))
        out.setdefault(kind, []).append((s, e))
    return out


def one(found, kind):
    rows = found.get(kind, [])
    need(len(rows) == 1, 'mp4_box_count:' + kind.decode('latin-1'))
    return rows[0]


def full(data, s):
    return data[s], s + 4  # version, body after version+flags


def table(data, s, e, row, name):
    _, body = full(data, s)
    need(body + 4 <= e, 'mp4_table:' + name)
    count = struct.unpack_from('>I', data, body)[0]
    size = struct.calcsize(row)
    need(count <= 1_000_000 and body + 4 + count * size <= e, 'mp4_table:' + name)
    return [struct.unpack_from(row, data, body + 4 + i * size) for i in range(count)]


def avcc(data, s, e):
    """Parse avc1 sample entry -> (length_size, [sps], [pps])."""
    need(e - s >= 78 + 8, 'mp4_avc1')
    width, height = struct.unpack_from('>HH', data, s + 24)
    need((width, height) == (WIDTH, HEIGHT), 'video_size')
    inner = children(data, s + 78, e, {b'avcC', b'pasp', b'colr', b'btrt', b'fiel'})
    cs, ce = one(inner, b'avcC')
    need(ce - cs >= 7 and data[cs] == 1 and data[cs + 1] == 100 and data[cs + 3] == 42, 'video_avcc')
    length_size = (data[cs + 4] & 3) + 1
    need(length_size == 4, 'video_avcc_length_size')
    pos, sets = cs + 5, []
    for mask in (0x1f, 0xff):
        need(pos < ce, 'video_avcc')
        count = data[pos] & mask
        pos += 1
        group = []
        for _ in range(count):
            need(pos + 2 <= ce, 'video_avcc')
            n = struct.unpack_from('>H', data, pos)[0]
            need(n > 0 and pos + 2 + n <= ce, 'video_avcc')
            group.append(data[pos + 2:pos + 2 + n])
            pos += 2 + n
        sets.append(group)
    sps, pps = sets
    need(len(sps) >= 1 and len(pps) >= 1, 'video_avcc_parameter_sets')
    for nal in sps:
        check_sps(nal)
    for nal in pps:
        need(nal[0] & 0x1f == 8, 'video_avcc_pps')
    if b'pasp' in inner:
        ps, pe = one(inner, b'pasp')
        need(pe - ps == 8 and struct.unpack_from('>II', data, ps) in ((1, 1),), 'video_sar')
    return length_size, sps, pps


def check_mp4(data, max_seconds):
    """Validate a qualified MP4; return (seconds, frames, annexb_bytes)."""
    need(isinstance(data, bytes) and 0 < len(data) <= VIDEO_MAX, 'video_size_bytes')
    top = children(data, 0, len(data), {b'ftyp', b'moov', b'mdat', b'free', b'skip', b'uuid'})
    need(next(boxes(data, 0, len(data)))[0] == b'ftyp', 'mp4_ftyp_first')
    one(top, b'ftyp')
    ms, me = one(top, b'moov')
    moov = children(data, ms, me, {b'mvhd', b'trak', b'udta', b'meta'})
    vs, _ = one(moov, b'mvhd')
    mv_version, mv_body = full(data, vs)
    movie_scale = struct.unpack_from('>I', data, mv_body + (16 if mv_version == 1 else 8))[0]
    need(movie_scale > 0, 'mp4_timescale')
    ts, te = one(moov, b'trak')
    trak = children(data, ts, te, {b'tkhd', b'mdia', b'edts', b'udta', b'meta'})
    ks, ke = one(trak, b'tkhd')
    version, body = full(data, ks)
    matrix_at = body + (32 if version == 1 else 20) + 16
    need(matrix_at + 36 + 8 <= ke, 'mp4_tkhd')
    need(struct.unpack_from('>9i', data, matrix_at) == (0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000), 'video_rotation')
    mds, mde = one(trak, b'mdia')
    mdia = children(data, mds, mde, {b'mdhd', b'hdlr', b'minf'})
    hs, he = one(mdia, b'hdlr')
    need(he - hs >= 12 and data[hs + 8:hs + 12] == b'vide', 'video_track_not_video')
    hd, _ = one(mdia, b'mdhd')
    version, body = full(data, hd)
    timescale = struct.unpack_from('>I', data, body + (16 if version == 1 else 8))[0]
    need(timescale > 0, 'mp4_timescale')
    ns, ne = one(mdia, b'minf')
    minf = children(data, ns, ne, {b'vmhd', b'dinf', b'stbl'})
    one(minf, b'vmhd')
    ds, de = one(minf, b'dinf')
    rs, re_ = one(children(data, ds, de, {b'dref'}), b'dref')
    refs = list(boxes(data, rs + 8, re_))
    need(struct.unpack_from('>I', data, rs + 4)[0] == 1 and len(refs) == 1 and refs[0][0] == b'url '
         and data[refs[0][1] + 3] & 1, 'video_external_data')
    ss, se = one(minf, b'stbl')
    stbl = children(data, ss, se, {b'stsd', b'stts', b'ctts', b'stss', b'stsc', b'stsz', b'stco', b'co64', b'sdtp', b'sgpd', b'sbgp'})
    ds, de = one(stbl, b'stsd')
    _, body = full(data, ds)
    entries = list(boxes(data, body + 4, de))
    need(struct.unpack_from('>I', data, body)[0] == 1 and len(entries) == 1 and entries[0][0] == b'avc1', 'video_codec_not_avc1')
    length_size, sps, pps = avcc(data, entries[0][1], entries[0][2])

    stts = table(data, *one(stbl, b'stts'), '>II', 'stts')
    frames = sum(c for c, _ in stts)
    need(frames > 0 and all(delta * FPS == timescale for _, delta in stts), 'video_frame_rate')
    seconds = frames / FPS
    need(seconds <= max_seconds + 1e-9, 'video_too_long')
    delta = timescale // FPS
    offsets_ct = []
    if b'ctts' in stbl:
        ctts = table(data, *one(stbl, b'ctts'), '>Ii', 'ctts')
        need(sum(c for c, _ in ctts) == frames, 'video_ctts_count')
        for c, o in ctts:
            need(c > 0 and o % delta == 0 and abs(o) <= 16 * delta, 'video_ctts_offset')
            offsets_ct.extend([o] * c)
    # Every frame lands on the 60/1 grid exactly once: the composition timeline is a permutation
    # of 0..frames-1 frame slots after the (single, standard) edit-list shift.
    shift = offsets_ct[0] if offsets_ct else 0
    pts = sorted(i * delta + (offsets_ct[i] if offsets_ct else 0) - shift for i in range(frames))
    need(pts == [i * delta for i in range(frames)], 'video_timeline')
    zs, ze = one(stbl, b'stsz')
    _, body = full(data, zs)
    uniform, count = struct.unpack_from('>II', data, body)
    need(count == frames and count <= 1_000_000, 'mp4_stsz')
    if uniform:
        sizes = [uniform] * count
    else:
        need(body + 8 + 4 * count <= ze, 'mp4_stsz')
        sizes = list(struct.unpack_from('>%dI' % count, data, body + 8))
    need((b'stco' in stbl) != (b'co64' in stbl), 'mp4_chunk_offsets')
    offsets = [o for (o,) in (table(data, *one(stbl, b'stco'), '>I', 'stco') if b'stco' in stbl
                              else table(data, *one(stbl, b'co64'), '>Q', 'co64'))]
    stsc = table(data, *one(stbl, b'stsc'), '>III', 'stsc')
    need(stsc and stsc[0][0] == 1 and all(a[0] < b[0] for a, b in zip(stsc, stsc[1:])), 'mp4_stsc')
    if b'edts' in trak:
        es, ee = one(trak, b'edts')
        ls, le = one(children(data, es, ee, {b'elst'}), b'elst')
        elst = table(data, ls, le, '>IiI' if data[ls] == 0 else '>QqI', 'elst')
        first_offset = offsets_ct[0] if offsets_ct else 0
        # Only the standard B-frame delay shift: one entry, rate 1, starting at the first
        # composition offset. Anything else changes timing and is refused (media-v1).
        need(len(elst) == 1 and elst[0][2] == 0x10000 and elst[0][1] == first_offset, 'video_edit_list')
        # The edit shows the whole track: its duration (movie timescale) is the frame count.
        need(elst[0][0] * FPS in range(frames * movie_scale - FPS, frames * movie_scale + FPS + 1) or elst[0][0] == 0, 'video_edit_list')

    # Sample offsets in decode order; derive Annex B by stream copy, inside an output budget
    # checked before every append (parameter sets repeated before IDRs included).
    per_idr = sum(len(x) + 4 for x in sps + pps)
    budget = min(STREAM_MAX, sum(sizes) + count * (per_idr + 16))
    out, sample, mdat = bytearray(), 0, [(s, e) for s, e in top[b'mdat']]
    spans = []
    rows = stsc + [(len(offsets) + 1, 0, 0)]
    for i in range(len(stsc)):
        first, per_chunk, desc = stsc[i]
        need(desc == 1 and per_chunk > 0, 'mp4_stsc')
        for chunk in range(first, rows[i + 1][0]):
            need(chunk <= len(offsets), 'mp4_stsc')
            pos = offsets[chunk - 1]
            for _ in range(per_chunk):
                need(sample < count, 'mp4_sample_count')
                size = sizes[sample]
                need(any(s <= pos and pos + size <= e for s, e in mdat), 'mp4_sample_outside_mdat')
                # Samples are disjoint byte ranges (checked before parsing): shared or overlapping
                # offsets would let a small file stand for a much larger stream.
                need(size > 0, 'mp4_sample_size')
                at = bisect.bisect_left(spans, (pos, pos + size))
                need((at == 0 or spans[at - 1][1] <= pos) and (at == len(spans) or pos + size <= spans[at][0]), 'mp4_sample_overlap')
                spans.insert(at, (pos, pos + size))
                need(len(out) + size + per_idr + 16 <= budget, 'video_stream_size')
                piece = annexb_sample(data[pos:pos + size], length_size, sps, pps, sample == 0)
                need(len(out) + len(piece) <= budget, 'video_stream_size')
                out += piece
                pos += size
                sample += 1
    need(sample == count, 'mp4_sample_count')
    return seconds, frames, bytes(out)


def annexb_sample(sample, length_size, sps, pps, first):
    """One MP4 sample to Annex B. Parameter sets from avcC precede every IDR that lacks its own
    (what ffmpeg's h264_mp4toannexb does); in-band SPS are checked like avcC ones."""
    nals, pos = [], 0
    while pos < len(sample):
        need(pos + length_size <= len(sample), 'video_nal_truncated')
        n = int.from_bytes(sample[pos:pos + length_size], 'big')
        need(n > 0 and pos + length_size + n <= len(sample), 'video_nal_truncated')
        nals.append(sample[pos + length_size:pos + length_size + n])
        pos += length_size + n
    need(nals, 'video_empty_sample')
    types = [nal[0] & 0x1f for nal in nals]
    for nal in nals:
        need(not nal[0] & 0x80, 'video_nal_header')
        if nal[0] & 0x1f == 7:
            check_sps(nal)
    need(not first or 5 in types, 'video_first_not_idr')
    out = bytearray()
    inserted = 5 in types and 7 not in types
    for nal in nals:
        if inserted and nal[0] & 0x1f == 5:
            for ps in sps + pps:
                out += START + ps
            inserted = False
        out += START + nal
    return bytes(out)
