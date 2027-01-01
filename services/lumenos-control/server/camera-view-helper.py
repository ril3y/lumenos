#!/usr/bin/python3
"""One owner camera live view for the dedicated web UID: checks, one JSON line, then ffmpeg's
mpjpeg bytes on the same socket. Reads nothing from the peer, writes no file, never starts camhub.
"""
import importlib.util,json,os,pwd,select,signal,socket,stat,struct,subprocess,time
from pathlib import Path
s=importlib.util.spec_from_file_location('camera_view_service_policy',Path(__file__).with_name('service_policy.py'));S=importlib.util.module_from_spec(s);s.loader.exec_module(S)
PEER_USER='lumenos-control'
DEVICE='/dev/video10'
FFMPEG='/usr/bin/ffmpeg'
BOUNDARY='lumenosview'
# Measured on the unit as a second /dev/video10 reader: 5 fps 540x960 portrait, about 1.2 Mbit/s.
ARGV=[FFMPEG,'-nostdin','-hide_banner','-loglevel','error','-f','v4l2','-i',DEVICE,
      '-vf','fps=5,scale=960:540:flags=fast_bilinear,transpose=1,format=yuvj420p',
      '-c:v','mjpeg','-q:v','7','-f','mpjpeg','-boundary_tag',BOUNDARY,'pipe:1']
POLL_S=0.5   # privacy, peer and child are looked at this often
GRACE_S=1.0  # SIGTERM, then SIGKILL after this
MAX_S=630    # own bound; control ends a view at 600 s and the unit's RuntimeMaxSec is 660
class Stop(Exception):pass
def control_uid():return pwd.getpwnam(PEER_USER).pw_uid
def camera_allowed():return S.PrivacyPolicy().allowed('camera')
def peer_uid(fd):
 # A borrowed socket object only for getsockopt; detach so the connection is not closed or made
 # non-blocking (ffmpeg writes to the same open file description).
 conn=socket.socket(fileno=fd)
 try:return struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
 finally:conn.detach()
def device_ready():
 try:return stat.S_ISCHR(os.stat(DEVICE).st_mode)and os.access(ARGV[0],os.X_OK)
 except OSError:return False
def line(fd,reply):
 view=memoryview((json.dumps(reply,separators=(',',':'))+'\n').encode())
 while view:view=view[os.write(fd,view):]
def refusal(fd):
 """The error code that refuses this connection, or None. Order: peer, privacy, device."""
 try:
  if peer_uid(fd)!=control_uid():return 'forbidden'
 except (OSError,KeyError,struct.error):return 'forbidden'
 if not camera_allowed():return 'privacy_camera_blocked'
 if not device_ready():return 'camera_unavailable'
 return None
def end(child):
 if child.poll()is None:
  child.terminate()
  try:child.wait(GRACE_S)
  except subprocess.TimeoutExpired:child.kill();child.wait()
def stream(fd):
 """Run ffmpeg with the socket as its stdout until the peer hangs up, privacy blocks or it exits.
 Returns the reason. The ok line is already written; a failed start simply closes the stream.
 """
 try:child=subprocess.Popen(ARGV,stdin=subprocess.DEVNULL,stdout=fd,close_fds=True)
 except OSError:return 'camera_unavailable'
 try:
  watch=select.poll();watch.register(fd,select.POLLRDHUP) # POLLHUP/POLLERR are always reported; POLLIN is not asked for
  deadline=time.monotonic()+MAX_S
  while True:
   if child.poll()is not None:return 'child_exit'
   if not camera_allowed():return 'privacy_camera_blocked'
   if time.monotonic()>=deadline:return 'max_time'
   if any(event&(select.POLLHUP|select.POLLERR|select.POLLRDHUP|select.POLLNVAL)for _,event in watch.poll(int(POLL_S*1000))):return 'peer_gone'
 except Stop:return 'stopped'
 finally:end(child)
def main(fd=0):
 try:
  error=refusal(fd)
  try:line(fd,{'ok':False,'error':error}if error else {'ok':True})
  except OSError:return 'peer_gone'
  return error or stream(fd)
 finally:
  try:os.close(fd)
  except OSError:pass
def stop(*_):raise Stop()
if __name__=='__main__':
 signal.signal(signal.SIGTERM,stop)
 try:main()
 except Stop:pass
