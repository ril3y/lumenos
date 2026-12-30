#!/usr/bin/env python3
from pathlib import Path
import platform,struct,subprocess,sys,json
p=Path(sys.argv[1]).resolve(strict=True);b=p.read_bytes()[:64]
if p.name not in {'gc520-product-host','gc520-policy-host','gc520-player-host','gc520-stage-host','gc520-overlay-host','gc520-api-host'} or b[:6]!=b'\x7fELF\x02\x01' or struct.unpack_from('<H',b,18)[0]!={'x86_64':62,'aarch64':183}.get(platform.machine()):raise SystemExit('refuse non-fake/non-native ELF before binfmt')
s={x.split()[-1].split('@')[0] for x in subprocess.check_output(['nm','-u',str(p)],text=True).splitlines() if x.split()}
if s&{'open','openat','fopen','ioctl','mmap','socket','connect','poll','dlopen','syscall','system','popen'} or any(x.startswith(('exec','gst_','wl_')) for x in s):raise SystemExit('refuse device/IPC/loader imports')
a=json.loads(subprocess.check_output([str(p)],text=True,timeout=180));assert a['pass'] and not a['device_execution'];print(json.dumps(a,sort_keys=True))
