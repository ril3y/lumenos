#!/usr/bin/env python3
"""Offline checks for one source-built kernel/DTB/module set. Never executes it."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct


class Invalid(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Invalid(reason)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def config_values(text):
    values = {}
    for line in text.splitlines():
        m = re.fullmatch(r'(CONFIG_[A-Za-z0-9_]+)=(.*)', line)
        n = re.fullmatch(r'# (CONFIG_[A-Za-z0-9_]+) is not set', line)
        if m or n:
            key, value = m.groups() if m else (n.group(1), 'n')
            require(key not in values, f'duplicate config key {key}')
            values[key] = value
    return values


def profile_config(profile):
    """A profile's own config assertions: {"CONFIG_X": "y" | "n" | "m" | value}."""
    values = profile.get('config', {})
    for key, value in values.items():
        require(isinstance(key, str) and key.startswith('CONFIG_') and isinstance(value, str),
                'invalid profile config entry %r' % key)
    return dict(values)


def check_config(actual, required, profile):
    got = config_values(actual)
    want = config_values(required)
    want.update(CONFIG_LOCALVERSION=json.dumps(profile['localversion']),
                CONFIG_CMA_SIZE_MBYTES=str(profile.get('cma_fallback_mib', profile['cma_mib'])))
    want.update(profile_config(profile))
    for key, value in want.items():
        require(got.get(key) == value, f'{key}: expected {value}, got {got.get(key)}')
    require(got.get('CONFIG_CMDLINE_FORCE', 'n') == 'n', 'forced kernel cmdline unsupported')
    require(got.get('CONFIG_MODULE_SIG_ALL', 'n') == 'n', 'automatic module signing is not deterministic')
    return got


def parse_fdt(data):
    """Bounded FDT structure reader; properties are bytes, no external execution."""
    require(len(data) >= 40, 'short DTB header')
    magic, total, off_struct, off_strings, off_rsv, version, last, _, sz_strings, sz_struct = struct.unpack_from('>10I', data)
    require(magic == 0xd00dfeed and total == len(data), 'DTB magic/length mismatch')
    require(version >= 17 and last <= 17, 'unsupported DTB version')
    require(40 <= off_rsv < total, 'invalid DTB reservation map')
    require(40 <= off_struct <= total - sz_struct and 40 <= off_strings <= total - sz_strings,
            'DTB block bounds')
    require(off_struct + sz_struct <= off_strings or off_strings + sz_strings <= off_struct,
            'overlapping DTB blocks')
    strings = data[off_strings:off_strings + sz_strings]
    pos, limit, stack, nodes = off_struct, off_struct + sz_struct, [], {}
    while pos + 4 <= limit:
        token = struct.unpack_from('>I', data, pos)[0]; pos += 4
        if token == 1:
            end = data.find(b'\0', pos, limit)
            require(end >= 0, 'unterminated DT node')
            name = data[pos:end].decode('ascii')
            require('/' not in name and (name or not stack), 'invalid DT node name')
            stack.append(name)
            path = '/' + '/'.join(stack[1:])
            require(path not in nodes, 'duplicate DT node')
            nodes[path] = {}
            pos = (end + 4) & ~3
        elif token == 2:
            require(bool(stack), 'unbalanced DT end node'); stack.pop()
        elif token == 3:
            require(stack and pos + 8 <= limit, 'invalid DT property')
            length, nameoff = struct.unpack_from('>II', data, pos); pos += 8
            require(nameoff < len(strings) and length <= limit - pos, 'DT property bounds')
            end = strings.find(b'\0', nameoff)
            require(end >= 0, 'unterminated DT property name')
            name = strings[nameoff:end].decode('ascii')
            props = nodes['/' + '/'.join(stack[1:])]
            require(name not in props, 'duplicate DT property')
            props[name] = data[pos:pos + length]; pos = (pos + length + 3) & ~3
        elif token == 4:
            continue
        elif token == 9:
            require(not stack and '/' in nodes, 'unbalanced/incomplete DTB')
            return nodes
        else:
            raise Invalid(f'unknown DT token {token}')
    raise Invalid('DTB missing end token')


def active(nodes, path):
    while True:
        if nodes.get(path, {}).get('status', b'okay\0') not in (b'okay\0', b'ok\0'):
            return False
        if path == '/':
            return True
        path = path.rsplit('/', 1)[0] or '/'


def check_dt(nodes, profile):
    require(b'lululemon,mirror-v1.1' in nodes['/'].get('compatible', b'').split(b'\0'),
            'wrong DT board compatible')
    reserved = nodes.get('/reserved-memory', {})
    require(reserved.get('ranges') == b'', 'reserved-memory must have empty ranges')
    cma = nodes.get('/reserved-memory/linux,cma', {})
    require(cma.get('compatible') == b'shared-dma-pool\0' and cma.get('reusable') == b''
            and cma.get('linux,cma-default') == b'', 'CMA must be default dynamic reusable pool')
    require('reg' not in cma and 'alloc-ranges' not in cma, 'CMA physical range must not be fixed')
    require(cma.get('size') == struct.pack('>Q', profile['cma_mib'] * 1024**2), 'wrong CMA size')
    require(nodes.get('/reserved-memory/rpmsg@b8000000', {}).get('reg') ==
            struct.pack('>4I', 0, 0xb8000000, 0, 0x400000), 'rpmsg reservation changed')
    require(nodes.get('/reserved-memory/rpmsg@b8000000', {}).get('no-map') == b'',
            'rpmsg no-map missing')
    require(b'cma=' not in nodes.get('/chosen', {}).get('bootargs', b''), 'conflicting cmdline CMA')
    compatible = {}
    handles = {}
    for path, props in nodes.items():
        for item in props.get('compatible', b'').split(b'\0'):
            if item and active(nodes, path):
                compatible.setdefault(item.decode('ascii'), []).append(path)
        if 'phandle' in props:
            require(len(props['phandle']) == 4 and props['phandle'] not in handles, 'invalid/duplicate phandle')
            handles[props['phandle']] = path
    required = ('vivante,gc', 'nxp,imx8mm-vpu-g1', 'nxp,imx8mq-vpu-g2', 'fsl,imx8mm-lcdif',
                'fsl,imx8mm-mipi-dsim', 'ti,sn65dsi83', 'panel-lvds',
                'ti,tas5805m', 'ovti,ov5640', 'brcm,bcm43455-fmac', 'brcm,bcm43438-bt')
    for item in required:
        require(item in compatible, f'missing active DT component {item}')
    require(len(compatible['vivante,gc']) == 2, 'need both GPU core nodes')
    amps = [nodes[p] for p in compatible['ti,tas5805m']]
    require({p.get('reg') for p in amps} == {struct.pack('>I', 0x2c), struct.pack('>I', 0x2f)}
            and len(amps) == 2, 'need both amp I2C addresses')
    for path, props in nodes.items():
        if 'remote-endpoint' in props and active(nodes, path):
            peer = handles.get(props['remote-endpoint'])
            require(peer and active(nodes, peer), f'dangling/inactive graph peer {path}')
            require(nodes[peer].get('remote-endpoint') == props.get('phandle') and 'phandle' in props,
                    f'nonreciprocal graph edge {path}')
    return compatible


def check_modules(root, release):
    modules = root / 'lib/modules' / release
    require(modules.is_dir() and not modules.is_symlink(), 'missing matching modules directory')
    required = {'etnaviv', 'hantro-vpu', 'mxsfb', 'samsung-dsim', 'ti-sn65dsi83', 'panel-lvds',
                'snd-soc-tas5805m', 'snd-soc-imx-card', 'snd-soc-fsl-sai', 'snd-soc-dmic',
                'imx-sdma', 'ov5640', 'imx7-media-csi', 'imx-mipi-csis', 'brcmfmac',
                'hci_uart', 'btbcm', 'v4l2loopback', 'mirror_reset_now'}
    found, records = set(), {}
    for path in sorted(modules.rglob('*.ko')):
        require(not path.is_symlink() and path.resolve().is_relative_to(modules.resolve()), 'module symlink escape')
        data = path.read_bytes()
        require(data[:6] == b'\x7fELF\x02\x01' and len(data) > 64 and
                struct.unpack_from('<H', data, 18)[0] == 183, f'wrong module architecture {path}')
        matches = re.findall(rb'(?:^|\0)vermagic=([^\0]+)\0', data)
        require(len(matches) == 1 and matches[0].split()[0].decode() == release,
                f'wrong/missing module vermagic {path}')
        found.add(path.stem); records[str(path.relative_to(root))] = digest(path)
    require(required <= found, 'missing module files: ' + ', '.join(sorted(required - found)))
    lines = (modules / 'modules.dep').read_text().splitlines()
    dep_files = set()
    for line in lines:
        name, sep, deps = line.partition(':')
        require(sep and name and name not in dep_files, 'malformed modules.dep')
        for entry in [name, *deps.split()]:
            p = modules / entry
            require(not Path(entry).is_absolute() and '..' not in Path(entry).parts and p.is_file(),
                    f'missing/escaping module dependency {entry}')
        dep_files.add(name)
    require({str(p.relative_to(modules)) for p in modules.rglob('*.ko')} <= dep_files,
            'module missing from modules.dep')
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--profile', default='mirror-cma256')
    parser.add_argument('--profiles', type=Path, default=Path(__file__).resolve().parents[1] / 'kernel/config/profiles.json')
    parser.add_argument('--required-config', type=Path, default=Path(__file__).resolve().parents[1] / 'kernel/config/mirror-required.config')
    args = parser.parse_args()
    profile = json.loads(args.profiles.read_text())['profiles'][args.profile]
    root = args.directory
    release = (root / 'kernelrelease').read_text().strip()
    require(re.fullmatch(r'[0-9][A-Za-z0-9.+_-]+', release), 'invalid kernel release')
    require(release == '6.18.60' + profile['localversion'], 'unexpected kernel release/profile')
    check_config((root / 'config').read_text(), args.required_config.read_text(), profile)
    image = (root / 'Image').read_bytes()
    require(len(image) > 64 and image[56:60] == b'ARM\x64', 'invalid AArch64 Image')
    require(not (struct.unpack_from('<Q', image, 24)[0] & 1), 'big-endian Image unsupported')
    components = check_dt(parse_fdt((root / 'imx8mm-mirror.dtb').read_bytes()), profile)
    records = check_modules(root / 'modules', release)
    result = {'schema': 1, 'profile': args.profile, 'kernelrelease': release,
              'cma_mib': profile['cma_mib'],
              'cma_fallback_mib': profile.get('cma_fallback_mib', profile['cma_mib']),
              'qualification': profile['qualification'],
              'components': components, 'modules': records,
              'artifacts': {n: digest(root / n) for n in ('Image', 'imx8mm-mirror.dtb', 'config')},
              'hardware_tested': False}
    (root / 'kernel-checks.json').write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print('PASS kernel/config/DT/module contract; hardware qualification pending')


if __name__ == '__main__':
    try:
        main()
    except (Invalid, OSError, ValueError, KeyError, UnicodeError) as error:
        raise SystemExit('REFUSED: ' + str(error))
