"""Small fixed-profile faststart writer for the broker's own baseline AVC samples.

It never parses app uploads. The fixed GStreamer worker supplies AVC AUs and avcC.
All writes, including scratch/copy, pass through a pre-write counting cap.
"""
import os
from pathlib import Path
import struct

WIDTH, HEIGHT, FPS = 540, 960, 15
POSTER_MAX = 256 * 1024
SAMPLE_MAX = 512 * 1024
MAX_FRAMES = 20 * FPS + 2


class CaptureError(ValueError):
    pass


def need(value, reason):
    if not value:
        raise CaptureError(reason)


def box(kind, data):
    need(type(kind) is bytes and len(kind) == 4 and len(data) <= 0xffffffff - 8, 'box_size')
    return struct.pack('!I', 8 + len(data)) + kind + data


def full(kind, data, flags=0):
    return box(kind, struct.pack('!I', flags) + data)


MATRIX = struct.pack('!9I', 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


def check_codec(raw):
    need(type(raw) is bytes and 7 <= len(raw) <= 4096 and raw[0] == 1 and raw[1] == 66
         and raw[4] & 3 == 3, 'avcc_profile')
    pos = 6
    count = raw[5] & 31
    need(1 <= count <= 4, 'avcc_sps')
    for _ in range(count):
        need(pos + 2 <= len(raw), 'avcc_short')
        size, = struct.unpack_from('!H', raw, pos)
        pos += 2
        need(0 < size <= 2048 and pos + size <= len(raw) and raw[pos] & 31 == 7, 'avcc_sps')
        pos += size
    need(pos < len(raw), 'avcc_pps')
    count, pos = raw[pos], pos + 1
    need(1 <= count <= 4, 'avcc_pps')
    for _ in range(count):
        need(pos + 2 <= len(raw), 'avcc_short')
        size, = struct.unpack_from('!H', raw, pos)
        pos += 2
        need(0 < size <= 2048 and pos + size <= len(raw) and raw[pos] & 31 == 8, 'avcc_pps')
        pos += size
    need(pos == len(raw), 'avcc_trailing')


def check_sample(raw):
    need(type(raw) is bytes and 0 < len(raw) <= SAMPLE_MAX, 'sample_size')
    pos, sync, slices = 0, False, 0
    while pos < len(raw):
        need(pos + 4 <= len(raw), 'sample_short')
        size, = struct.unpack_from('!I', raw, pos)
        pos += 4
        need(0 < size and pos + size <= len(raw) and not raw[pos] & 0x80, 'sample_nal')
        kind = raw[pos] & 31
        need(kind in (1, 5, 6, 7, 8, 9), 'sample_nal')
        sync |= kind == 5
        slices += kind in (1, 5)
        pos += size
    need(slices > 0, 'sample_no_picture')
    return sync


def moov(codec, sizes, syncs, durations, data_offset):
    count = len(sizes)
    duration = sum(durations)
    mvhd = full(b'mvhd', struct.pack('!IIII', 0, 0, FPS * 1000, duration)
                + struct.pack('!IHH', 0x10000, 0x100, 0) + b'\0' * 8 + MATRIX + b'\0' * 24 + struct.pack('!I', 2))
    tkhd = full(b'tkhd', struct.pack('!IIIII', 0, 0, 1, 0, duration) + b'\0' * 8
                + struct.pack('!HHHH', 0, 0, 0, 0) + MATRIX + struct.pack('!II', WIDTH << 16, HEIGHT << 16), 7)
    mdhd = full(b'mdhd', struct.pack('!IIIIHH', 0, 0, FPS * 1000, duration, 0x55c4, 0))
    hdlr = full(b'hdlr', b'\0' * 4 + b'vide' + b'\0' * 12 + b'LumenOS camera\0')
    avc1 = box(b'avc1', b'\0' * 6 + struct.pack('!H', 1) + b'\0' * 16
               + struct.pack('!HHIIIH', WIDTH, HEIGHT, 0x480000, 0x480000, 0, 1)
               + b'\0' * 32 + struct.pack('!HH', 0x18, 0xffff) + box(b'avcC', codec))
    stsd = full(b'stsd', struct.pack('!I', 1) + avc1)
    runs = []
    for delta in durations:
        if runs and runs[-1][1] == delta:
            runs[-1] = (runs[-1][0] + 1, delta)
        else:
            runs.append((1, delta))
    stts = full(b'stts', struct.pack('!I', len(runs)) + b''.join(struct.pack('!II', n, delta) for n, delta in runs))
    stsc = full(b'stsc', struct.pack('!IIII', 1, 1, count, 1))
    stsz = full(b'stsz', struct.pack('!II', 0, count) + b''.join(struct.pack('!I', size) for size in sizes))
    stco = full(b'stco', struct.pack('!II', 1, data_offset))
    stss = full(b'stss', struct.pack('!I', len(syncs)) + b''.join(struct.pack('!I', n) for n in syncs))
    stbl = box(b'stbl', stsd + stts + stsc + stsz + stco + stss)
    dinf = box(b'dinf', full(b'dref', struct.pack('!I', 1) + full(b'url ', b'', 1)))
    minf = box(b'minf', full(b'vmhd', b'\0' * 8, 1) + dinf + stbl)
    return box(b'moov', mvhd + box(b'trak', tkhd + box(b'mdia', mdhd + hdlr + minf)))


class CountedFile:
    def __init__(self, path, cap):
        self.path, self.cap, self.size = Path(path), cap, 0
        self.fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)

    def write(self, data):
        need(self.fd is not None and len(data) <= self.cap - self.size, 'capture_byte_cap')
        view = memoryview(data)
        while view:
            count = os.write(self.fd, view)
            need(count > 0, 'capture_short_write')
            self.size += count
            view = view[count:]

    def close(self, sync=False):
        fd, self.fd = self.fd, None
        if fd is not None:
            try:
                if sync:
                    os.fsync(fd)
            finally:
                os.close(fd)


class Recorder:
    def __init__(self, scratch, final_part, cap):
        self.raw = CountedFile(scratch, cap)
        self.final_part, self.cap = Path(final_part), cap
        self.codec, self.sizes, self.syncs = None, [], []
        self.last_pts = None
        self.points = []
        self.seconds = None

    def set_codec(self, raw):
        check_codec(raw)
        need(self.codec in (None, raw), 'codec_changed')
        self.codec = raw

    def sample(self, raw, pts_ns):
        need(self.codec is not None and len(self.sizes) < MAX_FRAMES and type(pts_ns) is int
             and pts_ns >= 0 and (self.last_pts is None or pts_ns > self.last_pts), 'sample_order')
        sync = check_sample(raw)
        need(bool(self.sizes) or sync, 'first_sample_not_idr')
        self.raw.write(raw)
        self.sizes.append(len(raw))
        self.last_pts = pts_ns
        self.points.append(pts_ns)
        if sync:
            self.syncs.append(len(self.sizes))

    def finish(self):
        need(self.codec is not None and self.sizes, 'capture_empty')
        self.raw.close(sync=True)
        durations = [max(1, ((b - a) * FPS * 1000 + 500_000_000) // 1_000_000_000)
                     for a, b in zip(self.points, self.points[1:])] + [1000]
        need(all(0 < n <= 2 * FPS * 1000 for n in durations) and sum(durations) <= 20 * FPS * 1000,
             'capture_timestamps')
        self.seconds = sum(durations) / (FPS * 1000)
        ftyp = box(b'ftyp', b'isom\0\0\x02\0isomiso2avc1mp41')
        meta = moov(self.codec, self.sizes, self.syncs, durations, 0)
        offset = len(ftyp) + len(meta) + 8
        meta = moov(self.codec, self.sizes, self.syncs, durations, offset)
        total = len(ftyp) + len(meta) + 8 + sum(self.sizes)
        need(total <= self.cap, 'capture_byte_cap')
        out = CountedFile(self.final_part, self.cap)
        try:
            out.write(ftyp + meta + struct.pack('!I4s', 8 + sum(self.sizes), b'mdat'))
            with self.raw.path.open('rb') as raw:
                for block in iter(lambda: raw.read(64 * 1024), b''):
                    out.write(block)
            need(out.size == total, 'capture_short')
            out.close(sync=True)
        finally:
            out.close()
        validate(self.final_part, self.cap)
        return total

    def close(self):
        self.raw.close()


def validate(path, cap):
    """Validate the fixed file's outer structure and faststart/sample-data boundary."""
    size = Path(path).stat().st_size
    need(24 <= size <= cap, 'mp4_size')
    kinds, offset = [], 0
    with Path(path).open('rb') as f:
        while offset < size:
            raw = f.read(8)
            need(len(raw) == 8, 'mp4_short')
            amount, kind = struct.unpack('!I4s', raw)
            need(8 <= amount <= size - offset, 'mp4_box')
            kinds.append(kind)
            f.seek(amount - 8, 1)
            offset += amount
    need(offset == size and kinds == [b'ftyp', b'moov', b'mdat'], 'mp4_structure')
