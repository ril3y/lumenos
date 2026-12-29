#!/usr/bin/env python3
"""lumenos-presence-cam — PROVISIONAL motion source for lumenos-dim.

Pulls tiny GRAY8 frames from the camera via GStreamer (which handles whatever the
sensor's native format is), frame-diffs consecutive frames in RAM, and on motion
writes the current epoch to PRESENCE_FILE (atomic rename). Frames are 48x36
grayscale, diffed in memory and never stored.

Motion score = percent of grid cells whose mean luma changed by more than
PER_CELL after subtracting the frame's median change. A person is a LOCAL change:
the earlier whole-frame mean-abs score sat near 0.3 on a still scene and a wave
moved it nowhere near its threshold of 8, while a uniform auto-exposure step
could. The median subtraction cancels the uniform step; the cell count keeps the
local movement. THRESHOLD is PROVISIONAL until qualified against a labelled
still/wave run on the unit (watch it with the debug overlay).

Room light: the same frames give the mean luma (0-100 %). AmbientGate turns that into
a dark/lit decision with two thresholds and a hold time, published as 1 or 0 in
AMBIENT_FILE for the dimmer's quiet policy. A flip either way also counts as presence:
someone worked a light switch. DARK_BELOW / LIT_ABOVE are PROVISIONAL like THRESHOLD;
the camera's auto-exposure and the screen's own glow both move the reading.

SCORE_FILE gets the latest scalar score each frame so the on-glass debug overlay
can show what THIS feeder sees. It is diagnostics only; nothing may act on it.

This is a stopgap so the dimmer works end-to-end today. The planned lumenos-gesture
service is intended to emit the SAME presence signal (PRESENCE_FILE / the gesture
state) and supersede this feeder — at which point this unit is disabled.
"""
import json
import os
import select
import statistics
import sys
import time
import tempfile
import subprocess
import signal

# Default to the SHARED camera loopback (camhub's output), never the raw sensor
# /dev/video0 — camhub is the sole producer of the sensor; opening video0 here
# would seize it. Another node needs a separately qualified ownership profile.
DEV = os.environ.get("DEVICE", "/dev/video10")
W = int(os.environ.get("WIDTH", "48"))
H = int(os.environ.get("HEIGHT", "36"))
FPS = int(os.environ.get("FPS", "5"))
THRESH = float(os.environ.get("THRESHOLD", "3"))        # % of cells changed => motion (PROVISIONAL)
PER_CELL = float(os.environ.get("PER_CELL", "10"))      # cell-mean luma change (0-255) that counts
CELL = int(os.environ.get("CELL", "3"))                 # cell edge in frame pixels
SFILE = os.environ.get("SCORE_FILE", "/run/lumenos/presence-score.json")
PFILE = os.environ.get("PRESENCE_FILE", "/run/lumenos/presence")
HFILE = os.environ.get("SOURCE_HEARTBEAT_FILE", "/run/lumenos/presence-health")
AFILE = os.environ.get("AMBIENT_FILE", "/run/lumenos/ambient-dark")
DARK_BELOW = float(os.environ.get("DARK_BELOW", "8"))   # % mean luma: at or under => room is dark (PROVISIONAL)
LIT_ABOVE = float(os.environ.get("LIT_ABOVE", "16"))    # % mean luma: at or over => room is lit
DARK_HOLD = float(os.environ.get("DARK_HOLD", "3"))     # seconds a reading must persist before the decision flips
WARMUP = int(os.environ.get("WARMUP_FRAMES", "8"))      # skip AE/AWB settling frames
# camhub (the loopback's producer) is Type=simple: systemd calls it started before its
# first frame reaches /dev/video10, so at boot the first open of the loopback fails.
# Wait for the first frame for at most STARTUP_WAIT seconds instead of a systemd
# restart loop (the unit stays Restart=no). A capture that ends AFTER frames have
# flowed is still a real failure and exits.
STARTUP_WAIT = float(os.environ.get("STARTUP_WAIT", "30"))
STARTUP_RETRY = float(os.environ.get("STARTUP_RETRY", "2"))


def cell_means(frame, width, height, cell):
    """Mean luma per cell, row-major; block means reject single-pixel noise."""
    gx, gy = width // cell, height // cell
    if len(frame) != width * height or gx < 1 or gy < 1:
        raise ValueError('frame/cell size mismatch')
    out = []
    for row in range(gy):
        rows = range(row * cell, (row + 1) * cell)
        for col in range(gx):
            x0 = col * cell
            out.append(sum(sum(frame[y * width + x0:y * width + x0 + cell]) for y in rows) / (cell * cell))
    return out


def changed_pct(cells, previous, per_cell):
    """Percent of cells that moved more than per_cell beyond the median change."""
    if len(cells) != len(previous) or not cells:
        raise ValueError('cell grids differ')
    delta = [c - p for c, p in zip(cells, previous)]
    shift = statistics.median(delta)
    return 100.0 * sum(1 for d in delta if abs(d - shift) > per_cell) / len(delta)


class AmbientGate:
    """Dark/lit decision from mean luma: two thresholds, and a flip only after `hold` seconds."""
    def __init__(self, dark_below, lit_above, hold):
        if not 0 <= dark_below < lit_above <= 100 or hold < 0:
            raise ValueError('ambient thresholds need 0 <= DARK_BELOW < LIT_ABOVE <= 100')
        self.dark_below, self.lit_above, self.hold = dark_below, lit_above, hold
        self.dark = False
        self.since = None                                # when the opposite reading began

    def update(self, level, now):
        """Feed one reading (0-100); return True when the decision just flipped."""
        opposite = level >= self.lit_above if self.dark else level <= self.dark_below
        if not opposite:
            self.since = None
            return False
        if self.since is None:
            self.since = now
        if now - self.since < self.hold:
            return False
        self.dark, self.since = not self.dark, None
        return True


def write_presence(ts,path=PFILE,text=None):
    d = os.path.dirname(path) or "."
    tmp=None
    try:
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d)
        # Root daemon writes; the unprivileged UI policy worker reads these
        # scalar-only values. Never grant it write access to the shared root.
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "w") as f:
            f.write(f"{ts:.3f}\n" if text is None else text)
        os.replace(tmp, path)
        return True
    except Exception as e:
        print(f"[presence-cam] presence write failed: {e}", file=sys.stderr)
        return False
    finally:
        if tmp and os.path.exists(tmp):os.unlink(tmp)


def _reap(proc):
    """Stop one capture process, close its pipe and return its exit status."""
    try:
        proc.terminate()
        try:
            return proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait(timeout=2)
    finally:
        if proc.stdout:
            proc.stdout.close()


def _read_frame(proc, fsz, deadline, clock):
    """Read exactly one frame from proc's stdout before `deadline`, else None.

    select() bounds every wait, so a capture that stays alive without writing (or
    writes part of a frame and stalls) cannot hold the startup wait open. Raw
    os.read() leaves the buffered proc.stdout empty for the main loop."""
    fd = proc.stdout.fileno()
    buf = bytearray()
    while len(buf) < fsz:
        left = deadline - clock()
        if left <= 0:
            return None
        ready, _, _ = select.select([fd], [], [], left)
        if not ready:
            return None
        chunk = os.read(fd, fsz - len(buf))
        if not chunk:                                    # capture ended
            return None
        buf += chunk
    return bytes(buf)


def start_capture(pipeline, fsz, wait=None, retry=None, *, popen=subprocess.Popen, clock=time.monotonic, sleep=time.sleep):
    """Start the pipeline and return (proc, first_frame) once a whole frame arrives.

    Every attempt, including its reads, ends by `wait` seconds after the call. A
    failed or stalled attempt is reaped and its pipe closed before the next one; on
    timeout returns (None, None)."""
    wait = STARTUP_WAIT if wait is None else wait
    retry = STARTUP_RETRY if retry is None else retry
    if not (0 <= wait <= 600 and 0 < retry <= 60):
        raise ValueError('STARTUP_WAIT must be 0-600 s and STARTUP_RETRY 0-60 s')
    deadline = clock() + wait
    attempt = 0
    while True:
        attempt += 1
        proc = popen(pipeline, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            frame = _read_frame(proc, fsz, deadline, clock)
        except BaseException:                            # SIGTERM while waiting: leave no gst behind
            _reap(proc)
            raise
        if frame is not None:
            if attempt > 1:
                print(f"[presence-cam] camera ready after {attempt} attempts", flush=True)
            return proc, frame
        rc = _reap(proc)
        if clock() + retry > deadline:
            print(f"[presence-cam] camera not ready after {wait:g} s ({attempt} attempts, last gst rc={rc})", file=sys.stderr)
            return None, None
        print(f"[presence-cam] camera not ready yet (gst rc={rc}); retrying in {retry:g} s", file=sys.stderr, flush=True)
        sleep(retry)


def main():
    if DEV!='/dev/video10':raise ValueError('provisional feeder requires camhub loopback /dev/video10')
    def stop(*_):raise SystemExit(0)
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    pipeline = [
        "gst-launch-1.0", "-q",
        "v4l2src", "device=" + DEV, "!",
        "videoconvert", "!", "videoscale", "!", "videorate", "drop-only=true", "!",
        f"video/x-raw,format=GRAY8,width={W},height={H},framerate={FPS}/1", "!",
        "fdsink", "fd=1", "sync=false",
    ]
    fsz = W * H
    print(f"[presence-cam] dev={DEV} {W}x{H}@{FPS}fps changed-cells>={THRESH}% per-cell>{PER_CELL} dark<={DARK_BELOW}% lit>={LIT_ABOVE}% -> {PFILE}", flush=True)
    # Deliberate start-bright seed, NOT evidence of a frame: the dimmer stays awake
    # while the camera comes up. Only real frames refresh the heartbeat (HFILE).
    if not write_presence(time.time()):
        raise RuntimeError('cannot publish initial presence')

    proc, first = start_capture(pipeline, fsz)
    if proc is None:
        sys.exit(1)
    prev = None
    n = 0
    score_ok = True
    gate = AmbientGate(DARK_BELOW, LIT_ABOVE, DARK_HOLD)
    if not write_presence(0, AFILE, "0\n"):
        raise RuntimeError('cannot publish ambient state')
    try:
        while True:
            buf, first = (first, None) if first is not None else (proc.stdout.read(fsz), None)
            if not buf or len(buf) < fsz:
                print(f"[presence-cam] capture ended (gst rc={proc.poll()})", file=sys.stderr)
                sys.exit(1)
            if not write_presence(time.monotonic(),HFILE):
                raise RuntimeError('cannot publish presence health')
            n += 1
            cells = cell_means(buf, W, H, CELL)
            if n <= WARMUP:
                prev = cells
                continue
            score = changed_pct(cells, prev, PER_CELL)
            prev = cells
            ambient = sum(cells) / len(cells) / 2.55
            flipped = gate.update(ambient, time.monotonic())
            if flipped and not write_presence(0, AFILE, "1\n" if gate.dark else "0\n"):
                raise RuntimeError('cannot publish ambient state')
            if flipped:
                print(f"[presence-cam] room {'dark' if gate.dark else 'lit'} at ambient {ambient:.1f}%", flush=True)
            moving = score >= THRESH or flipped
            if moving and not write_presence(time.time()):
                raise RuntimeError('cannot publish motion')
            if score_ok:                                 # diagnostics must never stop the feeder
                score_ok = write_presence(0, SFILE, json.dumps({
                    "score": round(score, 1), "threshold": THRESH, "perCell": PER_CELL,
                    "metric": "changed-cell-pct", "motion": moving,
                    "ambient": round(ambient, 1), "dark": gate.dark, "ts": round(time.time(), 2)}) + "\n")
    finally:
        try:
            proc.terminate()
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=2)
        finally:
            for stale in (HFILE, SFILE, AFILE):
                try:os.unlink(stale)
                except FileNotFoundError:pass


if __name__ == "__main__":
    main()
