#!/usr/bin/env python3
"""QEMU end-to-end of a trial boot with the real slot: make a disk whose control block
says active=a, trial=b, then boot slot b and report what lumenos-boot-ok did."""
import sys, subprocess, shutil, os, json
from pathlib import Path
sys.path.insert(0, 'tests')
import test_ab_uboot_sandbox as U
A = U.A
W = Path(sys.argv[1]); health = sys.argv[2]; tag = sys.argv[3]
tree = W / ('qtree-' + tag); shutil.rmtree(tree, ignore_errors=True)
for s in 'ab':
    (tree / 'slots' / s).mkdir(parents=True)
    for f in ('root.img', 'slot.json'):
        os.link(W / 'slot' / f, tree / 'slots' / s / f)
conf = tree / 'data/etc/upper/lumenos'
conf.mkdir(parents=True)
(conf / 'update.conf').write_text('OS_HEALTH_UNITS=%s\nOS_HEALTH_WAIT=30\n' % health)
part = W / ('qpart-%s.ext4' % tag); part.unlink(missing_ok=True)
size = 1536 * 1024 * 1024
UUID = '2f1c0d4e-8a3b-4c5d-9e6f-0123456789ab'
with open(part, 'wb') as f: f.truncate(size - (1 << 20))     # ext4 leaves the 1 MiB control reserve
subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-L', 'LUMENOS', '-U', UUID, '-d', str(tree), str(part)], check=True)
with open(part, 'r+b') as f:
    f.truncate(size)
    for off, copy in zip(A.copy_offsets(size), (A.pack(b'a', b'\0', 0, 1), A.pack(b'a', b'b', 2, 2))):
        f.seek(off); f.write(copy)                  # init, then a trial of b (boot.scr already counted one)
# A decoy disk, attached first, whose partition is also named "userdata" and carries its own
# control block in the same state. The updater must never read or write it.
DSIZE = 64 << 20
decoy_part = W / ('qdecoy-%s.ext4' % tag)
with open(decoy_part, 'wb') as f: f.truncate(DSIZE - (1 << 20))
subprocess.run(['/usr/sbin/mkfs.ext4', '-q', '-F', '-L', 'LUMENOS', '-U', '9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d', str(decoy_part)], check=True)
with open(decoy_part, 'r+b') as f:
    f.truncate(DSIZE)
    for off, copy in zip(A.copy_offsets(DSIZE), (A.pack(b'a', b'\0', 0, 1), A.pack(b'a', b'b', 2, 2))):
        f.seek(off); f.write(copy)
U.DATA_SECTORS = DSIZE // 512
U.gpt_disk(W / ('qdecoy-%s.img' % tag), decoy_part)
U.DATA_SECTORS = size // 512
U.gpt_disk(W / ('qdisk-%s.img' % tag), part)
log = W / ('qtrial-%s.log' % tag)
with open(log, 'w') as out:
    r = subprocess.run(['timeout', '420', 'qemu-system-aarch64', '-M', 'virt', '-cpu', 'cortex-a53', '-smp', '4',
                        '-m', '2048', '-nographic', '-no-reboot', '-kernel', str(W / 'slot/Image'),
                        '-initrd', str(W / 'slot/initrd'),
                        '-drive', 'file=%s,if=virtio,format=raw' % (W / ('qdecoy-%s.img' % tag)), '-drive',
                        'file=%s,if=virtio,format=raw' % (W / ('qdisk-%s.img' % tag)),
                        '-append', 'console=ttyAMA0 panic=-1 lumenos.slot=b lumenos.datauuid=' + UUID], stdout=out, stderr=subprocess.STDOUT)
print('qemu exit', r.returncode)
with open(W / ('qdisk-%s.img' % tag), 'rb') as f:
    copies = b''
    for off in A.copy_offsets(size):
        f.seek(U.DATA_LBA * 512 + off); copies += f.read(512)
    _, block = A.choose(copies)
print('control block after boot:', A.describe(block))
with open(W / ('qdecoy-%s.img' % tag), 'rb') as f:
    copies = b''
    for off in A.copy_offsets(DSIZE):
        f.seek(U.DATA_LBA * 512 + off); copies += f.read(512)
    _, block = A.choose(copies)
print('DECOY control block after boot:', A.describe(block))
for line in log.read_text(errors='replace').splitlines():
    if 'lumenos-os-update' in line or 'boot-ok' in line or 'Boot-OK' in line.lower() or '"event"' in line or 'reboot' in line.lower():
        print('  ', line[:200])
