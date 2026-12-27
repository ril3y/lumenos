"""The vendored onnxruntime wheel: lock shape and every refusal of read_runtime/fetch_runtime,
on small fake wheels (no network, no real wheel needed)."""
import hashlib
import io
import json
import re
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wakeword_support import REPO, SERVICE, load_tool  # noqa: E402

PREP = load_tool('prepare_wakeword_runtime', REPO / 'image/prepare-wakeword.py')
REAL = json.loads((REPO / 'build/locks/wakeword-runtime.json').read_text())


def wheel_bytes(members, symlink=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for name, data in members.items():
            z.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, 'target')
    return buf.getvalue()



def outside_repo_tmp():
    """A temporary-directory parent outside the checkout (the system temp dir unless it is
    inside the repository, as in CI, then /tmp, then /var/tmp)."""
    for candidate in (tempfile.gettempdir(), '/tmp', '/var/tmp'):
        path = Path(candidate).resolve()
        if path.is_dir() and path != REPO.resolve() and REPO.resolve() not in path.parents:
            return str(path)
    raise unittest.SkipTest('no temporary directory outside the repository')

class FakeRuntime:
    def __init__(self, folder, members=None, lock_members=None, symlink=None, raw=None):
        self.folder = Path(folder)
        members = members or {'onnxruntime/__init__.py': b'x = 1\n', 'onnxruntime-9.9.dist-info/WHEEL': b'w\n'}
        raw = raw if raw is not None else wheel_bytes(members, symlink)
        pins = lock_members if lock_members is not None else members
        self.lock = {'schema': 1, 'target': PREP.VENDOR, 'python_abi': 'cp313', 'architecture': 'arm64',
                     'wheel': {'name': 'onnxruntime', 'version': '9.9', 'filename': 'onnxruntime-9.9-fake.whl',
                               'url': 'https://invalid.example/onnxruntime-9.9-fake.whl',
                               'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)},
                     'files': {n: {'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()} for n, d in pins.items()}}
        (self.folder / 'lock.json').write_text(json.dumps(self.lock))
        (self.folder / 'onnxruntime-9.9-fake.whl').write_bytes(raw)

    def patch(self):
        return mock.patch.object(PREP, 'RUNTIME_LOCK', self.folder / 'lock.json')


class RuntimeLockTests(unittest.TestCase):
    def test_real_lock_pins_the_a53_safe_wheel(self):
        self.assertEqual(REAL['wheel']['name'], 'onnxruntime')
        self.assertEqual(REAL['wheel']['version'], '1.23.2')
        self.assertEqual(REAL['wheel']['sha256'], '45d127d6e1e9b99d1ebeae9bcd8f98617a812f53f46699eafeb976275744826b')
        self.assertTrue(REAL['wheel']['url'].startswith('https://files.pythonhosted.org/'))
        self.assertEqual(REAL['target'], 'opt/lumenos/wakeword/vendor')
        self.assertIn('onnxruntime/capi/onnxruntime_pybind11_state.cpython-313-aarch64-linux-gnu.so', REAL['files'])
        self.assertFalse(any('.data/' in n for n in REAL['files']), 'no scripts/data from the wheel')
        PREP.runtime_lock()

    def test_debian_onnxruntime_is_not_required(self):
        text = (REPO / 'image/required-wakeword-packages.txt').read_text()
        names = [l.split()[0] for l in text.splitlines() if l.strip() and not l.startswith('#')]
        self.assertNotIn('python3-onnxruntime', names)
        reference = (REPO / 'image/packages.txt').read_text().split()
        for pkg in ('python3-onnxruntime', 'libonnxruntime1.21', 'libdnnl3.6', 'libonnx1t64', 'libxnnpack0.20241108'):
            self.assertNotIn(pkg, reference)

    def test_launchers_put_vendor_ahead_of_dist_packages(self):
        for tool in ('lumenos-wakeword', 'lumenos-wakeword-bench'):
            text = (SERVICE / tool).read_text()
            self.assertIn("sys.path.insert(1, os.path.join(", text)
            self.assertIn("'vendor')", text)

    def test_build_fetches_and_stages_the_same_cache(self):
        text = (REPO / 'image/build-image.sh').read_text()
        fetch = re.search(r'--fetch-runtime "(\$\w+)"', text)
        stage = re.search(r'--runtime-wheels "(\$\w+)"', text)
        self.assertIsNotNone(fetch)
        self.assertIsNotNone(stage)
        self.assertEqual(fetch.group(1), '$WAKEWORD_RUNTIME')
        self.assertEqual(stage.group(1), '$WAKEWORD_RUNTIME')
        self.assertLess(text.index('--fetch-runtime'), text.index('rm -rf "$WORK"'))
        self.assertLess(text.index('rm -rf "$WORK"'), text.index('--runtime-wheels'))


def build_fragment(name):
    """The exact lines of build-image.sh for one step, run for real in bash."""
    text = (REPO / 'image/build-image.sh').read_text()
    if name == 'cache':
        start = text.index('WAKEWORD_RUNTIME=${WAKEWORD_RUNTIME:-')
        end = text.index('python3 -I "$REPO/image/prepare-wakeword.py" --fetch-runtime')
        return text[start:end] + 'echo "$WAKEWORD_RUNTIME"\n'
    line = next(l for l in text.splitlines() if l.startswith('rm -rf "$WORK"'))
    return line + '\n'


def run_fragment(name, env):
    return subprocess.run(['bash', '-euo', 'pipefail', '-c', build_fragment(name)], env=dict(env, PATH='/usr/bin:/bin'),
                          capture_output=True, text=True)


class BuildLifecycleTests(unittest.TestCase):
    """The verified wheel must survive step 1's work-directory reset: fetch, run the script's
    real cache guard and reset lines, then stage from what is left."""

    def setUp(self):
        # build-image.sh refuses a runtime cache inside the repository, and CI points TMPDIR at
        # build/out/test-tmp inside it: these fixtures must live outside the checkout.
        self.dir = tempfile.TemporaryDirectory(dir=outside_repo_tmp())
        self.addCleanup(self.dir.cleanup)
        self.base = Path(self.dir.name)

    def env(self, work, cache=None):
        env = {'REPO': str(REPO), 'WORK': str(work), 'ROOT': str(work / 'rootfs'), 'OUT': str(work / 'dist')}
        if cache is not None:
            env['LUMENOS_WAKEWORD_RUNTIME'] = str(cache)
        return env

    def test_wheel_survives_the_work_reset_and_stages(self):
        work, cache = self.base / 'work', self.base / 'cache'
        work.mkdir()
        (work / 'stale').write_text('old build')
        result = run_fragment('cache', self.env(work, cache))
        self.assertEqual(result.returncode, 0, result.stderr)
        resolved = Path(result.stdout.strip())
        self.assertEqual(resolved, cache.resolve())
        cache.mkdir()
        fake = FakeRuntime(cache)
        with fake.patch():
            PREP.fetch_runtime(resolved, offline=True)
            reset = run_fragment('reset', self.env(work))
            self.assertEqual(reset.returncode, 0, reset.stderr)
            self.assertFalse((work / 'stale').exists())
            self.assertIn(PREP.VENDOR + '/onnxruntime/__init__.py', PREP.read_runtime(resolved))

    def test_cache_inside_work_or_repo_refused(self):
        work = self.base / 'work'
        for cache in (work, work / 'locked-inputs/wakeword-runtime', self.base, REPO, REPO / 'cache', Path('/')):
            with self.subTest(cache=cache):
                result = run_fragment('cache', self.env(work, cache))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('outside', result.stderr)

    def test_default_cache_is_outside_work(self):
        result = run_fragment('cache', self.env(self.base / 'work'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '/var/cache/lumenos/wakeword-runtime')


class ReadRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_good_wheel_unpacks_under_vendor(self):
        fake = FakeRuntime(self.dir.name)
        with fake.patch():
            out = PREP.read_runtime(self.dir.name)
        self.assertEqual(out, {PREP.VENDOR + '/onnxruntime/__init__.py': b'x = 1\n',
                               PREP.VENDOR + '/onnxruntime-9.9.dist-info/WHEEL': b'w\n'})

    def test_wheel_hash_mismatch_refused(self):
        fake = FakeRuntime(self.dir.name)
        (Path(self.dir.name) / 'onnxruntime-9.9-fake.whl').write_bytes(wheel_bytes({'onnxruntime/__init__.py': b'evil'}))
        with fake.patch(), self.assertRaisesRegex(PREP.PrepareError, 'differs'):
            PREP.read_runtime(self.dir.name)

    def test_extra_or_missing_member_refused(self):
        members = {'onnxruntime/__init__.py': b'x', 'onnxruntime/extra.py': b'y'}
        fake = FakeRuntime(self.dir.name, members, lock_members={'onnxruntime/__init__.py': b'x'})
        with fake.patch(), self.assertRaisesRegex(PREP.PrepareError, 'member set'):
            PREP.read_runtime(self.dir.name)

    def test_member_bytes_differ_from_pin_refused(self):
        fake = FakeRuntime(self.dir.name, {'onnxruntime/__init__.py': b'x'}, lock_members={'onnxruntime/__init__.py': b'z'})
        with fake.patch(), self.assertRaisesRegex(PREP.PrepareError, 'member differs'):
            PREP.read_runtime(self.dir.name)

    def test_symlink_member_refused(self):
        raw = wheel_bytes({'onnxruntime/__init__.py': b'x'}, symlink='onnxruntime/link')
        fake = FakeRuntime(self.dir.name, {'onnxruntime/__init__.py': b'x'},
                           lock_members={'onnxruntime/__init__.py': b'x', 'onnxruntime/link': b'target'}, raw=raw)
        with fake.patch(), self.assertRaisesRegex(PREP.PrepareError, 'regular file'):
            PREP.read_runtime(self.dir.name)

    def test_unsafe_lock_paths_refused(self):
        for bad in ('../etc/passwd', '/abs', 'a//b', 'a/./b', 'a\\b'):
            with self.subTest(bad=bad):
                fake = FakeRuntime(self.dir.name, {'onnxruntime/__init__.py': b'x'}, lock_members={bad: b'x'})
                with fake.patch(), self.assertRaisesRegex(PREP.PrepareError, 'unsafe path'):
                    PREP.runtime_lock()

    def test_offline_fetch_without_wheel_refused(self):
        fake = FakeRuntime(self.dir.name)
        (Path(self.dir.name) / 'onnxruntime-9.9-fake.whl').unlink()
        with fake.patch(), self.assertRaisesRegex(PREP.PrepareError, 'offline'):
            PREP.fetch_runtime(self.dir.name, offline=True)

    def test_interrupted_download_does_not_block_or_leak(self):
        fake = FakeRuntime(self.dir.name)
        wheel = Path(self.dir.name) / 'onnxruntime-9.9-fake.whl'
        raw = wheel.read_bytes()
        wheel.unlink()
        stale = Path(self.dir.name) / 'onnxruntime-9.9-fake.whl.download'
        stale.write_bytes(b'partial')

        class Body(io.BytesIO):
            def __enter__(self):
                return self

        with fake.patch(), mock.patch.object(PREP.urllib.request, 'urlopen', return_value=Body(raw)):
            PREP.fetch_runtime(self.dir.name)
        self.assertEqual(wheel.read_bytes(), raw)
        self.assertFalse(stale.exists())
        wheel.unlink()
        with fake.patch(), mock.patch.object(PREP.urllib.request, 'urlopen', return_value=Body(b'evil')), \
                self.assertRaisesRegex(PREP.PrepareError, 'hash mismatch'):
            PREP.fetch_runtime(self.dir.name)
        self.assertFalse(stale.exists())
        self.assertFalse(wheel.exists())

    def test_onnx_install_without_wheels_refused_before_writing(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(PREP, 'verify_models', return_value={}):
            with self.assertRaisesRegex(PREP.PrepareError, 'runtime-wheels'):
                PREP.install(root, self.dir.name, ('onnx',))
            self.assertEqual(list(Path(root).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
