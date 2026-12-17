#!/usr/bin/env python3
"""Kernel contracts with regular synthetic fixtures; no target or kernel execution."""
import copy
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), REPO / 'scripts' / (name + '.py'))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


ck = load('check-kernel-build')
builder = load('build-kernel')
PROFILE = json.loads((REPO / 'kernel/config/profiles.json').read_text())['profiles']['mirror-cma256']


def nodes():
    out = {'/': {'compatible': b'lululemon,mirror-v1.1\0fsl,imx8mm\0'},
           '/reserved-memory': {'ranges': b''},
           '/reserved-memory/linux,cma': {'compatible': b'shared-dma-pool\0',
                'reusable': b'', 'linux,cma-default': b'', 'size': struct.pack('>Q', 256 * 1024**2)},
           '/reserved-memory/rpmsg@b8000000': {'reg': struct.pack('>4I', 0, 0xb8000000, 0, 0x400000), 'no-map': b''}}
    for idx, item in enumerate(('vivante,gc', 'vivante,gc', 'nxp,imx8mm-vpu-g1', 'nxp,imx8mq-vpu-g2', 'fsl,imx8mm-lcdif',
                'fsl,imx8mm-mipi-dsim', 'ti,sn65dsi83', 'panel-lvds',
                'ovti,ov5640', 'brcm,bcm43455-fmac', 'brcm,bcm43438-bt')):
        out['/component' + str(idx)] = {'compatible': item.encode() + b'\0'}
    for addr in (0x2c, 0x2f):
        out[f'/amp@{addr:x}'] = {'compatible': b'ti,tas5805m\0', 'reg': struct.pack('>I', addr)}
    return out


class KernelContracts(unittest.TestCase):
    def test_real_baseline_lowercase_symbols_survive_merge(self):
        base = (REPO / 'kernel/kernel.config').read_text()
        required = (REPO / 'kernel/config/mirror-required.config').read_text()
        # Parse independently of the production helper: real Kconfig names such
        # as PCA954x, CCI5xx and FONT_8x16 contain lowercase letters.
        expected = {}
        for line in base.splitlines():
            if line.startswith('CONFIG_') and '=' in line:
                key, value = line.split('=', 1)
            elif line.startswith('# CONFIG_') and line.endswith(' is not set'):
                key, value = line[2:-11], 'n'
            else:
                continue
            if any(c.islower() for c in key):
                expected[key] = value
        self.assertEqual(len(expected), 17)
        merged = ck.config_values(builder.configure_text(base, required, PROFILE))
        self.assertEqual({key: merged.get(key) for key in expected}, expected)
        self.assertEqual(merged['CONFIG_I2C_MUX_PCA954x'], 'y')
        with self.assertRaisesRegex(ck.Invalid, 'duplicate'):
            ck.config_values('CONFIG_I2C_MUX_PCA954x=y\n# CONFIG_I2C_MUX_PCA954x is not set\n')

    def test_r2_uses_dt_pool_with_original_kconfig_fallback(self):
        profile = json.loads((REPO / 'kernel/config/profiles.json').read_text())['profiles']['mirror-cma256-r2']
        self.assertEqual(profile['cma_mib'], 256)
        self.assertEqual(profile['cma_fallback_mib'], 32)
        self.assertEqual(profile['localversion'], '-lumenos-cma256-r2')
        required = (REPO / 'kernel/config/mirror-required.config').read_text()
        actual = builder.configure_text((REPO / 'kernel/kernel.config').read_text(), required, profile)
        ck.check_config(actual, required, profile)
        with self.assertRaisesRegex(ck.Invalid, 'CMA_SIZE_MBYTES'):
            ck.check_config(actual.replace('CONFIG_CMA_SIZE_MBYTES=32', 'CONFIG_CMA_SIZE_MBYTES=256'), required, profile)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'board.dts'
            path.write_text((REPO / 'kernel/imx8mm-mirror.dts').read_text())
            builder.apply_profile(path, profile)
            self.assertIn('size = <0 0x10000000>;', path.read_text())
        ck.check_dt(nodes(), profile)

    def test_config_diff_includes_removed_and_new_symbols(self):
        self.assertEqual(builder.config_diff('CONFIG_OLD=y\nCONFIG_SAME=m\n',
                                            'CONFIG_NEW=y\nCONFIG_SAME=m\n'),
                         {'CONFIG_NEW': [None, 'y'], 'CONFIG_OLD': ['y', None]})

    def test_patch_directory_isolated_from_parent_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp); source = parent / 'source'; source.mkdir()
            (parent / 'file').write_text('parent stays unchanged\n')
            (source / 'file').write_text('before\n')
            patch = parent / 'change.patch'
            patch.write_text('--- a/file\n+++ b/file\n@@ -1 +1 @@\n-before\n+after\n')
            builder.apply_patch(source, patch)
            self.assertEqual((source / 'file').read_text(), 'after\n')
            self.assertEqual((parent / 'file').read_text(), 'parent stays unchanged\n')

    def test_locked_inputs_and_order(self):
        lock = json.loads((REPO / 'build/locks/kernel-sources.json').read_text())
        self.assertEqual(len(builder.verify_inputs(REPO, lock)), 9)
        changed = copy.deepcopy(lock); changed['inputs']['kernel/kernel.config'] = '0' * 64
        with self.assertRaisesRegex(builder.checks.Invalid, 'changed'):
            builder.verify_inputs(REPO, changed)

    def test_required_config_after_merge(self):
        required = (REPO / 'kernel/config/mirror-required.config').read_text()
        actual = builder.configure_text((REPO / 'kernel/kernel.config').read_text(), required, PROFILE)
        ck.check_config(actual, required, PROFILE)
        with self.assertRaisesRegex(ck.Invalid, 'DRM_ETNAVIV'):
            ck.check_config(actual.replace('CONFIG_DRM_ETNAVIV=m', '# CONFIG_DRM_ETNAVIV is not set'), required, PROFILE)

    def test_ble_disabled_kernel_cannot_satisfy_hardware_acceptance(self):
        required = (REPO / 'kernel/config/mirror-required.config').read_text()
        base = (REPO / 'kernel/kernel.config').read_text()
        self.assertEqual(ck.config_values(base).get('CONFIG_BT_LE'), 'y')
        self.assertEqual(ck.config_values(required).get('CONFIG_BT_LE'), 'y')
        actual = builder.configure_text(base, required, PROFILE)
        ck.check_config(actual, required, PROFILE)
        for rejected in ('# CONFIG_BT_LE is not set', 'CONFIG_BT_LE=m'):
            with self.assertRaisesRegex(ck.Invalid, 'BT_LE'):
                ck.check_config(actual.replace('CONFIG_BT_LE=y', rejected), required, PROFILE)

    def test_dsp_status_requires_kernel_sha256_library(self):
        required = (REPO / 'kernel/config/mirror-required.config').read_text()
        actual = builder.configure_text((REPO / 'kernel/kernel.config').read_text(), required, PROFILE)
        self.assertEqual(ck.config_values(required).get('CONFIG_CRYPTO_LIB_SHA256'), 'y')
        with self.assertRaisesRegex(ck.Invalid, 'CRYPTO_LIB_SHA256'):
            ck.check_config(actual.replace('CONFIG_CRYPTO_LIB_SHA256=y', '# CONFIG_CRYPTO_LIB_SHA256 is not set'), required, PROFILE)

    def test_duplicate_config_rejected(self):
        with self.assertRaisesRegex(ck.Invalid, 'duplicate'):
            ck.config_values('CONFIG_CMA=y\nCONFIG_CMA=n\n')

    def test_profile_changes_only_pool_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'board.dts'
            original = (REPO / 'kernel/imx8mm-mirror.dts').read_text(); path.write_text(original)
            builder.apply_profile(path, PROFILE)
            result = path.read_text()
            self.assertTrue(result.startswith(original))
            self.assertIn('size = <0 0x10000000>;', result[len(original):])
            self.assertNotIn('reg =', result[len(original):])

    def test_dt_components_and_pool(self):
        ck.check_dt(nodes(), PROFILE)
        for change, reason in [('size', 'size'), ('reg', 'fixed')]:
            bad = nodes(); bad['/reserved-memory/linux,cma'][change] = b'\0' * 8
            with self.assertRaisesRegex(ck.Invalid, reason): ck.check_dt(bad, PROFILE)

    def test_dt_inactive_parent_and_amp_roles_reject(self):
        bad = nodes(); bad['/']['status'] = b'disabled\0'
        with self.assertRaisesRegex(ck.Invalid, 'active'): ck.check_dt(bad, PROFILE)
        bad = nodes(); del bad['/amp@2f']
        with self.assertRaisesRegex(ck.Invalid, 'amp'): ck.check_dt(bad, PROFILE)

    def test_dt_graph_must_be_reciprocal(self):
        good = nodes()
        good['/endpoint1'] = {'phandle': struct.pack('>I', 1), 'remote-endpoint': struct.pack('>I', 2)}
        good['/endpoint2'] = {'phandle': struct.pack('>I', 2), 'remote-endpoint': struct.pack('>I', 1)}
        ck.check_dt(good, PROFILE)
        good['/endpoint2']['remote-endpoint'] = struct.pack('>I', 3)
        with self.assertRaisesRegex(ck.Invalid, 'graph'): ck.check_dt(good, PROFILE)

    def test_dt_conflicting_cmdline_rejected(self):
        bad = nodes(); bad['/chosen'] = {'bootargs': b'console=tty0 cma=128M\0'}
        with self.assertRaisesRegex(ck.Invalid, 'conflicting'): ck.check_dt(bad, PROFILE)

    def test_dtb_short_bounds_and_tokens(self):
        for data in (b'bad', struct.pack('>10I', 0xd00dfeed, 40, 200, 0, 0, 17, 16, 0, 0, 8)):
            with self.assertRaises(ck.Invalid): ck.parse_fdt(data)
        # Minimal externally formatted root-only structure.
        body = struct.pack('>I', 1) + b'\0' * 4 + struct.pack('>2I', 2, 9)
        header = struct.pack('>10I', 0xd00dfeed, 56 + len(body), 56, 56 + len(body), 40, 17, 16, 0, 0, len(body))
        self.assertEqual(ck.parse_fdt(header + b'\0' * 16 + body), {'/': {}})

    def test_deterministic_module_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'modules'; source.mkdir()
            (source / 'sample').write_bytes(b'module')
            builder.deterministic_archive(source, root / 'one.gz', 1793365601)
            (source / 'sample').touch()
            builder.deterministic_archive(source, root / 'two.gz', 1793365601)
            self.assertEqual((root / 'one.gz').read_bytes(), (root / 'two.gz').read_bytes())

    def test_module_wrong_vermagic_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); mods = root / 'lib/modules/new-release'; mods.mkdir(parents=True)
            elf = bytearray(128); elf[:6] = b'\x7fELF\x02\x01'; struct.pack_into('<H', elf, 18, 183)
            (mods / 'example.ko').write_bytes(elf + b'\0vermagic=old-release SMP\0')
            with self.assertRaisesRegex(ck.Invalid, 'vermagic'): ck.check_modules(root, 'new-release')


if __name__ == '__main__':
    unittest.main()
