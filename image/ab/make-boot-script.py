#!/usr/bin/env python3
"""Generate the LumenOS A/B boot.scr (layout ab-1) for the Mirror's stock U-Boot 2020.04.

The script applies exactly the control-block rules in services/lumenos-ab/lumenos-abctl:
validate both copies (magic at both ends, complement check, field rules), choose the
valid copy with the higher seq, decrement a trial's tries by rewriting the OTHER copy,
and boot the trial slot only if that write succeeded; otherwise boot the active slot.
Only a counted trial falls back (to the active slot) if its files do not load. The
active slot never falls back: the other slot may be an exhausted, uncounted or failed
trial. A counter at seq ffffffff is not advanced (seq never wraps).

It never runs saveenv. The only device write is one 512-byte sector inside userdata,
in its last MiB, outside the ext4 (see CONTROL_RESERVE in lumenos-abctl).

    image/ab/make-boot-script.py --userdata-lba 14991360 --userdata-sectors N \
        --data-uuid UUID --out boot.scr [--cmd-out boot.cmd]

--userdata-lba and --userdata-sectors are that unit's userdata partition start and size,
read from its GPT at install time (lemonshatter); --data-uuid is the UUID of the ext4 the
installer made there. None is a constant. The initramfs mounts only the filesystem with
that UUID (lumenos.datauuid=), never merely the first partition named userdata.
--iface/--dev exist for tests against U-Boot's sandbox build (host 0); the Mirror uses mmc 2.
"""
import argparse
import re
import struct
import sys
import time
import zlib

BUF = 0x4fe00000            # two control-block copies: BUF, BUF+0x200
KERNEL, FDT, INITRD = 0x40480000, 0x44480000, 0x48000000
BOOTARGS = ('console=tty0 console=ttymxc1,115200 rootwait fbcon=rotate:3 consoleblank=0 '
            'quiet loglevel=3 lumenos.layout=ab-1')
UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
COPY_FROM_END = (2048, 1024)   # sectors before the partition end: copy 0, copy 1 (lumenos-abctl)


def control_lbas(start, sectors):
    """Absolute LBAs of copy 0 and copy 1 for a userdata partition at `start`, `sectors` long."""
    if not 0 < start < 1 << 40 or not 8192 <= sectors < 1 << 40:
        raise ValueError('userdata partition out of range')
    return tuple(start + sectors - d for d in COPY_FROM_END)
LETTER = {'61': 'a', '62': 'b'}


def validate(base, flag):
    """Hush that sets ${flag}=1 if the copy at `base` is valid (same rules as unpack())."""
    a = lambda off: '*0x%x' % (base + off)
    lines = ['setenv %s 0' % flag,
             'if itest.l %s == 0x42414d4c && itest.l %s == 0x42414d4c && itest.b %s == 1; then' % (a(0), a(0x1fc), a(4)),
             # 16-bit reads: on 64-bit U-Boot 2020.04, setexpr.l reads 8 bytes (get_arg only
             # special-cases .b and .w), so .l would run into the tail magic.
             ] + ['  setexpr.w ab_x%d %s ^ %s' % (i, a(2 * i), a(0x1f0 + 2 * i)) for i in range(6)] + [
             '  if ' + ' && '.join('itest ${ab_x%d} == ffff' % i for i in range(6)) + '; then',
             '    setexpr.b ab_va %s' % a(5),
             '    setexpr.b ab_vt %s' % a(6),
             '    setexpr.b ab_vn %s' % a(7),
             '    if itest ${ab_va} == 61 || itest ${ab_va} == 62; then',
             '      if itest ${ab_vt} == 0; then',
             '        if itest ${ab_vn} == 0; then setenv %s 1; fi' % flag,
             '      elif itest ${ab_vt} == 61 || itest ${ab_vt} == 62; then',
             '        if itest ${ab_vt} != ${ab_va}; then setenv %s 1; fi' % flag,
             '      fi',
             '    fi',
             '  fi',
             'fi']
    return lines


def branch(sel, iface, lbas):
    """Hush for 'copy `sel` was chosen': maybe decrement into the other copy, pick slots."""
    me, other = BUF + sel * 0x200, BUF + (1 - sel) * 0x200
    other_lba = lbas[1 - sel]
    a = lambda base, off: '0x%x' % (base + off)
    lines = ['  setexpr.b ab_a *%s' % a(me, 5),
             '  setexpr.b ab_t *%s' % a(me, 6),
             '  setexpr.b ab_n *%s' % a(me, 7),
             # itest.l reads exactly 32 bits (unlike setexpr.l on 64-bit U-Boot).
             '  if itest ${ab_t} != 0 && itest ${ab_n} > 0 && itest.l *%s != ffffffff; then' % a(me, 8),
             '    cp.b %s %s 200' % (a(me, 0), a(other, 0)),
             '    setexpr ab_n ${ab_n} - 1',
             '    mw.b %s ${ab_n}' % a(other, 7),
             # seq: setexpr.l reads 8 bytes here (bytes 12-15 ride along); mw.l stores the
             # low 32 bits, so the result is (seq + 1) mod 2^32 as in lumenos-abctl.
             '    setexpr.l ab_s *%s + 1' % a(other, 8),   # < ffffffff, so no carry is lost
             '    mw.l %s ${ab_s}' % a(other, 8)]
    for off in range(0, 12, 2):
        lines += ['    setexpr.w ab_c *%s ^ ffff' % a(other, off),
                  '    mw.w %s ${ab_c}' % a(other, 0x1f0 + off)]
    lines += ['    if %s write %s 0x%x 1; then' % (iface, a(other, 0), other_lba),
              '      setenv ab_boot_hex ${ab_t}; setenv ab_fall_ok 1',
              '    else',
              '      echo "A/B: control block write failed; booting the active slot"',
              '      setenv ab_boot_hex ${ab_a}',
              '    fi',
              '  else',
              '    setenv ab_boot_hex ${ab_a}',
              '  fi']
    return lines


def script(lbas, data_uuid, iface='mmc', dev='2', part='9'):
    if len(lbas) != 2 or not all(0 < x < 1 << 40 for x in lbas) or lbas[1] - lbas[0] < 1024:
        raise ValueError('control copy LBAs out of range')
    if not UUID.match(data_uuid):
        raise ValueError('data UUID must be a lower-case UUID')
    lines = ['# LumenOS A/B boot, layout ab-1 (generated by image/ab/make-boot-script.py).',
             '# Never saves the environment. Writes at most one sector of userdata.',
             'setenv ab_boot_hex 61',
             'setenv ab_fall_ok 0',
             'setenv ab_ok0 0',
             'setenv ab_ok1 0',
             # Numeric only: itest parses words as hex, so 'none' would equal 0.
             'setenv ab_sel 0',
             '%s dev %s' % (iface, dev),
             # Each copy is read on its own: one unreadable copy leaves the other usable.
             'if %s read 0x%x 0x%x 1; then' % (iface, BUF, lbas[0])]
    lines += ['  ' + l for l in validate(BUF, 'ab_ok0')]
    lines += ['fi', 'if %s read 0x%x 0x%x 1; then' % (iface, BUF + 0x200, lbas[1])]
    lines += ['  ' + l for l in validate(BUF + 0x200, 'ab_ok1')]
    lines += ['fi',
              'if itest ${ab_ok0} == 1 && itest ${ab_ok1} == 1; then',
              '  if itest.l *0x%x >= *0x%x; then setenv ab_sel 1; else setenv ab_sel 2; fi' % (BUF + 8, BUF + 0x208),
              'elif itest ${ab_ok0} == 1; then',
              '  setenv ab_sel 1',
              'elif itest ${ab_ok1} == 1; then',
              '  setenv ab_sel 2',
              'fi']
    for sel in (0, 1):
        lines += ['if itest ${ab_sel} == %d; then' % (sel + 1)] + branch(sel, iface, lbas) + ['fi']
    # Map hex letters to slot names; the fallback is always the other slot.
    lines += ['if itest ${ab_boot_hex} == 62; then setenv ab_boot b; setenv ab_fall a; else setenv ab_boot a; setenv ab_fall b; fi']
    for var, guard in (('ab_boot', 'itest 1 == 1'), ('ab_fall', 'itest ${ab_fall_ok} == 1')):
        src = '%s:%s' % (dev, part)
        lines += ['if %s && ext4load %s %s 0x%x /slots/${%s}/Image && ext4load %s %s 0x%x /slots/${%s}/imx8mm-mirror.dtb'
                  ' && ext4load %s %s 0x%x /slots/${%s}/initrd; then'
                  % (guard, iface, src, KERNEL, var, iface, src, FDT, var, iface, src, INITRD, var),
                  '  setenv bootargs "%s lumenos.datauuid=%s lumenos.slot=${%s}"' % (BOOTARGS, data_uuid, var),
                  '  echo "A/B: booting slot ${%s}"' % var,
                  '  booti 0x%x 0x%x:${filesize} 0x%x' % (KERNEL, INITRD, FDT),
                  'fi']
    lines += ['echo "A/B: no slot could be loaded"']
    return '\n'.join(lines) + '\n'


def legacy_image(text, epoch=None, name=b'LumenOS A/B boot'):
    """Wrap as a U-Boot legacy script image (what `mkimage -T script` makes)."""
    body = text.encode()
    payload = struct.pack('>II', len(body), 0) + body
    header = bytearray(64)
    struct.pack_into('>IIIIIII', header, 0, 0x27051956, 0, epoch if epoch is not None else int(time.time()),
                     len(payload), 0, 0, zlib.crc32(payload) & 0xffffffff)
    header[28:32] = bytes([5, 22, 6, 0])          # OS linux, arch arm64, type script, no compression
    header[32:32 + len(name)] = name
    struct.pack_into('>I', header, 4, zlib.crc32(bytes(header)) & 0xffffffff)
    return bytes(header) + payload


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--userdata-lba', type=int, required=True)
    ap.add_argument('--userdata-sectors', type=int, required=True)
    ap.add_argument('--data-uuid', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--cmd-out')
    ap.add_argument('--epoch', type=int, default=0, help='header timestamp (0 for reproducible output)')
    ap.add_argument('--iface', default='mmc')
    ap.add_argument('--dev', default='2')
    ap.add_argument('--part', default='9')
    a = ap.parse_args(argv)
    text = script(control_lbas(a.userdata_lba, a.userdata_sectors), a.data_uuid, a.iface, a.dev, a.part)
    if a.cmd_out:
        open(a.cmd_out, 'x').write(text)
    with open(a.out, 'xb') as f:
        f.write(legacy_image(text, a.epoch))
    return 0


if __name__ == '__main__':
    sys.exit(main())
