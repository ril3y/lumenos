"""Host-only receipt transport tests; no Cog/WPE or presentation qualification."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'services/cog-native-ack'

class CogNativeAckTests(unittest.TestCase):
    def test_real_host_wire_and_nonblocking_socket_model(self):
        if not shutil.which('cc'):
            self.skipTest('host C compiler unavailable')
        with tempfile.TemporaryDirectory(prefix='lumenos-cog-ack-') as tmp:
            output = Path(tmp) / 'wire-client'
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'tests/cog-native-ack/wire-client.c'),
                            '-Wl,--wrap=lstat', '-Wl,--wrap=getgrnam', '-Wl,--wrap=connect',
                            '-Wl,--wrap=getsockopt', '-Wl,--wrap=recvmsg', '-o', str(output)], check=True)
            result = subprocess.run([str(output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('assertions PASS (host only)', result.stdout)

    def test_isolated_script_logic_model(self):
        if not shutil.which('node'):
            self.skipTest('node unavailable')
        result = subprocess.run(['node', str(ROOT / 'tests/cog-native-ack/isolated-world.mjs')],
                                check=True, capture_output=True, text=True)
        self.assertIn('logic model only', result.stdout)

    @unittest.skipUnless(os.environ.get('LUMENOS_COG_TEST_SDK'), 'actual WPE private SDK not supplied')
    def test_actual_wpe_jsc_callback_model(self):
        sdk = Path(os.environ['LUMENOS_COG_TEST_SDK']).resolve()
        env = dict(os.environ, PKG_CONFIG_PATH=str(sdk / 'usr/lib/x86_64-linux-gnu/pkgconfig'))
        version = subprocess.check_output(['pkg-config', '--modversion', 'wpe-webkit-2.0'], env=env, text=True).strip()
        self.assertEqual(version, '2.48.3')
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'wpe-webkit-2.0'], env=env, text=True).split()
        with tempfile.TemporaryDirectory(prefix='lumenos-cog-wpe-') as tmp:
            output = Path(tmp) / 'callback-model'
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'tests/cog-native-ack/wpe-callback-model.c'),
                            str(BASE / 'ack-wire.c'), str(BASE / 'ack-client.c'),
                            '-Wl,--wrap=webkit_web_view_get_uri',
                            '-Wl,--wrap=jsc_value_array_buffer_get_data',
                            '-Wl,--wrap=webkit_web_view_evaluate_javascript',
                            '-Wl,--wrap=webkit_policy_decision_ignore',
                            '-Wl,--wrap=webkit_navigation_policy_decision_get_navigation_action',
                            '-Wl,--wrap=webkit_navigation_action_get_request',
                            '-Wl,--wrap=webkit_uri_request_get_uri',
                            '-Wl,--wrap=prctl', '-Wl,--wrap=ack_client_start', *flags, '-o', str(output)], check=True)
            env['LD_LIBRARY_PATH'] = str(sdk / 'usr/lib/x86_64-linux-gnu')
            result = subprocess.run([str(output)], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('no WebView/IPC/presentation gate', result.stdout)

    def test_script_header_is_exact_generated_source(self):
        expected = ('/* Generated from isolated-world.js; SPDX-License-Identifier: MIT */\n'
                    '#define ACK_SCRIPT_TEMPLATE \\\n' + ' \\\n'.join(json.dumps(line + '\n') for line in
                    (BASE / 'isolated-world.js').read_text().splitlines()) + '\n')
        self.assertEqual((BASE / 'ack-script.h').read_text(), expected)

    def test_no_image_or_launcher_activation(self):
        # Only the standalone disabled patch may introduce the launch flag.
        launcher = (ROOT / 'services/lumenos-kiosk/lumenos-kiosk-launch').read_text()
        self.assertNotIn('native-renderer-ack', launcher)
        self.assertNotIn('native-renderer-ack', (ROOT / 'scripts/ui/mirror-ui.sh').read_text())
        for path in [ROOT / 'image/packages.txt', *sorted((ROOT / 'image').glob('required-*-packages.txt'))]:
            self.assertNotIn('cog-native-ack', path.read_text(), str(path))
            self.assertNotIn('native-renderer-ack', path.read_text(), str(path))
        for path in [ROOT / 'image/build-image.sh', ROOT / 'image/derive-from-parent.py']:
            self.assertNotIn('prepare-cog-native-ack', path.read_text(), str(path))
        self.assertIn('cog', (ROOT / 'image/required-web-packages.txt').read_text().splitlines())
        patch = (BASE / 'cog-0.18.4-native-ack.patch').read_text()
        self.assertIn("value: false", patch)
        self.assertIn("wpe_target_api != '2.0'", patch)

    def test_source_boundary_does_not_represent_transport_as_proof(self):
        source = (BASE / 'cog-ack-bridge.c').read_text()
        self.assertIn('WEBKIT_USER_CONTENT_INJECT_TOP_FRAME', source)
        self.assertIn('ACK_WORLD,allow,NULL', source)
        self.assertIn('register_script_message_handler(b->manager,ACK_HANDLER,ACK_WORLD)', source)
        self.assertLess(source.index('jsc_value_array_buffer_get_size'), source.index('jsc_value_array_buffer_get_data'))
        self.assertIn('No reconnect/reinjection', source)
        self.assertNotIn('SoftwareOwnership', source)
        self.assertNotIn('window.postMessage', (BASE / 'isolated-world.js').read_text())

if __name__ == '__main__':
    unittest.main()
