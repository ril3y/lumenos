#!/usr/bin/python3
"""Fixed, network-free GStreamer camera worker. Only appsink bytes go to the broker.

No output path is accepted and this process writes no clip/poster files. SIGUSR1 requests EOS;
SIGTERM is process-group retirement. Device/caps/rotation are fixed pending device qualification.
"""
import importlib.util
import os
from pathlib import Path
import signal
import sys
import threading
import time

spec = importlib.util.spec_from_file_location('camera_wire', Path(__file__).with_name('wire.py'))
wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wire)


def main():
    if sys.argv[1:] not in (['preview'], ['capture']):
        return 2
    kind = sys.argv[1]
    # Optional build prerequisite; failure is typed through the worker's nonzero exit, never fallback.
    import gi
    gi.require_version('Gst', '1.0')
    from gi.repository import Gst
    Gst.init(None)
    eos_requested = threading.Event()
    stopped = threading.Event()
    signal.signal(signal.SIGUSR1, lambda *_: eos_requested.set())
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    write_lock = threading.Lock()
    os.set_blocking(1, False)

    def emit(header, payload=b''):
        raw = wire.encode(header, payload)
        end = time.monotonic() + 0.25
        with write_lock:
            view = memoryview(raw)
            while view:
                try:
                    count = os.write(1, view)
                    if count <= 0:
                        raise OSError('short worker write')
                    view = view[count:]
                except BlockingIOError:
                    if stopped.is_set() or time.monotonic() >= end:
                        raise OSError('worker backpressure')
                    time.sleep(0.002)

    source = ('v4l2src name=camera device=/dev/video10 do-timestamp=true ! '
              'video/x-raw,format=UYVY,width=1920,height=1080,framerate=30/1 ! '
              'identity name=fresh ! queue max-size-buffers=2 max-size-bytes=0 max-size-time=0 leaky=downstream ! '
              'videoflip method=clockwise ! videoscale ! videoconvert ! '
              'video/x-raw,width=540,height=960,format=I420 ! ')
    if kind == 'preview':
        tail = ('videorate drop-only=true ! video/x-raw,framerate=8/1 ! jpegenc quality=75 ! '
                'appsink name=jpeg emit-signals=false sync=false max-buffers=1 drop=true')
    else:
        tail = ('tee name=split '
                'split. ! queue max-size-buffers=2 leaky=downstream ! videorate drop-only=true ! '
                'video/x-raw,framerate=15/1 ! x264enc speed-preset=ultrafast tune=zerolatency '
                'bitrate=1200 key-int-max=15 bframes=0 cabac=false byte-stream=false ! '
                'video/x-h264,profile=baseline,stream-format=avc,alignment=au ! '
                'appsink name=packet emit-signals=false sync=false max-buffers=2 drop=false '
                'split. ! queue max-size-buffers=1 leaky=downstream ! valve name=poster_gate ! '
                'jpegenc quality=65 ! appsink name=poster emit-signals=false sync=false max-buffers=1 drop=true')
    pipeline = Gst.parse_launch(source + tail)
    seq, previous_pts = 0, None
    probe_error = []

    def source_probe(_pad, info):
        nonlocal seq, previous_pts
        buffer = info.get_buffer()
        if buffer is None:
            return Gst.PadProbeReturn.OK
        try:
            pts = int(buffer.pts)
            if pts == Gst.CLOCK_TIME_NONE or (previous_pts is not None and pts <= previous_pts):
                raise ValueError('source timestamp did not advance')
            previous_pts = pts
            seq += 1
            emit({'t': 'source', 'seq': seq, 'pts_ns': pts, 'monotonic_ns': time.monotonic_ns()})
        except BaseException as exc:
            probe_error.append(type(exc).__name__)
            stopped.set()
            return Gst.PadProbeReturn.DROP
        return Gst.PadProbeReturn.OK

    pipeline.get_by_name('fresh').get_static_pad('src').add_probe(Gst.PadProbeType.BUFFER, source_probe)
    sinks = [('jpeg', pipeline.get_by_name('jpeg'))] if kind == 'preview' else [
        ('packet', pipeline.get_by_name('packet')), ('poster', pipeline.get_by_name('poster'))]
    codec, poster_sent, eos_sent = None, False, False
    bus = pipeline.get_bus()
    try:
        if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            return 1
        while not stopped.is_set():
            if eos_requested.is_set() and not eos_sent:
                pipeline.send_event(Gst.Event.new_eos())
                eos_sent = True
            for name, sink in sinks:
                if name == 'poster' and poster_sent:
                    continue
                sample = sink.emit('try-pull-sample', 20_000_000)
                if sample is None:
                    continue
                buffer = sample.get_buffer()
                ok, mapping = buffer.map(Gst.MapFlags.READ)
                if not ok:
                    return 1
                try:
                    data = bytes(mapping.data)
                finally:
                    buffer.unmap(mapping)
                if name == 'packet' and codec is None:
                    caps = sample.get_caps().get_structure(0)
                    value = caps.get_value('codec_data')
                    if value is None:
                        return 1
                    ok, mapping = value.map(Gst.MapFlags.READ)
                    if not ok:
                        return 1
                    try:
                        codec = bytes(mapping.data)
                    finally:
                        value.unmap(mapping)
                    if len(codec) > 4096:
                        return 1
                    emit({'t': 'codec'}, codec)
                emit({'t': name, 'pts_ns': int(buffer.pts)}, data)
                if name == 'poster':
                    poster_sent = True
                    pipeline.get_by_name('poster_gate').set_property('drop', True)
            message = bus.pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if message is not None:
                if message.type == Gst.MessageType.ERROR:
                    return 1
                emit({'t': 'eos'})
                return 0
        return 1 if probe_error else 0
    finally:
        pipeline.set_state(Gst.State.NULL)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ImportError, OSError, ValueError):
        raise SystemExit(1) from None
