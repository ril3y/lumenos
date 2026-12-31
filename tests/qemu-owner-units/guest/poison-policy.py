#!/usr/bin/python3
"""Explicit policy-foreign negative fixture, on the explicit NEXT trial or committed negative boot.
Never staged in an image. Append an inert comment, not executable test code.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


def main():
    if sys.argv[1:] not in ([],['--committed']):return 2
    committed=sys.argv[1:]==['--committed']
    phase='committed-foreign' if committed else 'trial'
    if 'lumenos.qemutest='+phase not in Path('/proc/cmdline').read_text().split():return 2
    path='/etc/lumenos/update-dispatch';fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        row=os.fstat(fd)
        if not(stat.S_ISREG(row.st_mode) and row.st_uid==0 and row.st_nlink==1 and stat.S_IMODE(row.st_mode)==0o755 and 0<row.st_size<512*1024):return 2
        before=os.read(fd,row.st_size);os.lseek(fd,0,os.SEEK_END)
        marker=b'\n# QEMU deliberate unrecognized-policy negative fixture\n'
        if os.write(fd,marker)!=len(marker):return 2
        os.fsync(fd)
        fact={'before':hashlib.sha256(before).hexdigest(),'after':hashlib.sha256(before+marker).hexdigest(),'fixture':'policy-foreign-committed' if committed else 'policy-foreign'}
        Path('/run/lumenos-qemu-policy-poison.json').write_text(json.dumps(fact))
    finally:os.close(fd)
    # Keep the unhealthy-trial verdict observable instead of powering off before
    # the driver can record it. This is a runtime-only negative fixture.
    if not committed:subprocess.run(['systemctl','mask','--runtime','reboot.target','systemd-reboot.service'],check=True)
    return 0

if __name__=='__main__':raise SystemExit(main())
