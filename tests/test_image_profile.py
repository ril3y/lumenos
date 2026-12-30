"""Rooted file inspection tests: regular fixtures only, no chroot/GPU/mounts."""
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("image_profile", REPO / "image/check-image-profile.py")
PROFILE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROFILE)
ELF = b"\x7fELF\x02\x01" + bytes(12) + struct.pack("<H", 183)


class ImageProfile(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, name, data=b"fixture"):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o644)
        parent = p.parent
        while parent != self.root:
            parent.chmod(0o755)
            parent = parent.parent
        return p

    def test_generic_image_refuses_per_unit_owner_bootstrap_identity(self):
        self.complete()
        for name in ('etc/lumenos/control.json','etc/lumenos/control-info.json','var/lib/lumenos-control-bootstrap','var/lib/lumenos-control-tls'):
            for linked in (False,True):
                path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True)
                if linked:path.symlink_to('/missing-owner-identity')
                else:path.write_text('per-unit')
                with self.subTest(name=name,linked=linked),self.assertRaisesRegex(ValueError,'owner identity'):self.inspect()
                path.unlink()

    def test_absolute_symlink_uses_image_root(self):
        self.put("usr/lib/real", ELF)
        (self.root / "alias").symlink_to("/usr/lib/real")
        self.assertEqual(PROFILE.file_record(self.root, "alias", True)["resolved"], "usr/lib/real")

    def test_symlink_escape_loop_and_wrong_arch_refuse(self):
        (self.root / "escape").symlink_to("../outside")
        (self.root / "loop").symlink_to("loop")
        for name in ("escape", "loop"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                PROFILE.image_path(self.root, name)
        self.put("x86", ELF[:18] + struct.pack("<H", 62))
        with self.assertRaisesRegex(ValueError, "AArch64"):
            PROFILE.file_record(self.root, "x86", True)

    def complete(self):
        for name in PROFILE.GPU_FILES + PROFILE.UI_ELF_FILES + PROFILE.MEDIA_ELF_FILES:
            self.put(name, ELF)
        for name in PROFILE.AUDIO_MODULES:
            self.put("lib/modules/test/" + name, ELF)
        self.put("lib/modules/test/modules.dep", "".join(n + ":\n" for n in PROFILE.AUDIO_MODULES).encode())
        for name in ("etc/asound.conf", "var/lib/alsa/asound.state", "usr/local/sbin/mirror-firstboot"):
            self.put(name)
        for name in PROFILE.RUNTIME_FILES:
            source=REPO / 'rootfs/overlay' / name
            if name=='usr/local/lib/lumenos-update/os_delta.py':source=REPO/'services/lumenos-update/os_delta.py'
            if not source.exists():source=REPO/'services/lumenos-dim'/Path(name).name
            self.put(name,source.read_bytes())
        self.put("packages.json", json.dumps({"target_architecture": "arm64", "packages": [{"package": "weston"}]}).encode())
        self.put("Image", b"kernel")
        self.put("dtb", bytes.fromhex("d00dfeed") + struct.pack(">I", 8))

    def inspect(self, **kwargs):
        import os
        return PROFILE.inspect_root(self.root, "test", self.root / "packages.json", self.root / "Image", self.root / "dtb", owner=os.geteuid(), **kwargs)

    def test_release_flavor_refuses_debug_only_files(self):
        self.complete()
        self.assertEqual(self.inspect()["image_flavor"], "release")
        for name in PROFILE.DEBUG_ONLY_FILES:
            with self.subTest(name=name):
                path = self.put(name, b"debug\n")
                with self.assertRaisesRegex(ValueError, "debug-only file in release image"):
                    self.inspect()
                self.assertEqual(self.inspect(flavor="debug")["image_flavor"], "debug")
                path.unlink()
        with self.assertRaisesRegex(ValueError, "flavor"):
            self.inspect(flavor="shipping")

    def test_source_commit_and_tree_state_are_recorded_and_release_needs_clean(self):
        self.complete()
        self.assertEqual(self.inspect()["source"], {"commit": None, "tree_clean": None})
        commit = "0123456789abcdef0123456789abcdef01234567"
        self.assertEqual(self.inspect(source_commit=commit, source_tree_clean=True)["source"],
                         {"commit": commit, "tree_clean": True})
        self.assertFalse(self.inspect(flavor="debug", source_commit=commit, source_tree_clean=False)["source"]["tree_clean"])
        with self.assertRaisesRegex(ValueError, "modified checkout"):
            self.inspect(source_commit=commit, source_tree_clean=False)
        for bad in ("HEAD", commit[:12], commit.upper()):
            with self.assertRaisesRegex(ValueError, "40 lowercase hex"):
                self.inspect(source_commit=bad, source_tree_clean=True)
        with self.assertRaisesRegex(ValueError, "together"):
            self.inspect(source_commit=commit)

    def test_hardware_acceptance_requires_actual_executable_arm64_tools(self):
        self.complete()
        spec=importlib.util.spec_from_file_location('hardware_policy_test',REPO/'image/hardware-acceptance-policy.py')
        policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
        receipt={'schema_version':1,'target_architecture':'arm64','packages':[
            {'package':name,'version':'fixture','architecture':'arm64'} for name in sorted(policy.required_packages())]}
        source=self.put('hardware.json',json.dumps(receipt).encode())
        self.put('lib/firmware/regulatory.db',b'regulatory fixture')
        self.put('lib/firmware/regulatory.db.p7s',b'signature fixture')
        for name in policy.COMMANDS:self.put('usr/bin/'+name,ELF).chmod(0o755)
        result=self.inspect(hardware_packages=source)
        self.assertEqual(result['hardware_acceptance_packages'],receipt)
        tool=self.root/'usr/bin/ethtool';tool.unlink()
        with self.assertRaisesRegex(ValueError,'tool missing'):self.inspect(hardware_packages=source)
        self.put('usr/bin/ethtool',ELF[:18]+struct.pack('<H',62)).chmod(0o755)
        with self.assertRaisesRegex(ValueError,'AArch64'):self.inspect(hardware_packages=source)
        self.put('usr/bin/ethtool',ELF).chmod(0o644)
        with self.assertRaisesRegex(ValueError,'nonexecutable'):self.inspect(hardware_packages=source)

    def test_acceptance_fixture_manifest_cannot_relabel_changed_bytes(self):
        self.complete()
        self.inspect()
        fixture = self.root / 'usr/share/lumenos/acceptance/fixtures/vpu-g2-8.hevc'
        original = fixture.read_bytes()
        fixture.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, 'fixture bytes'):
            self.inspect()
        manifest = self.root / 'usr/share/lumenos/acceptance/fixtures/manifest.json'
        data = json.loads(manifest.read_text())
        data['fixtures']['hevc']['sha256'] = PROFILE.digest(fixture)
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'fixture manifest'):
            self.inspect()


    def test_mesa_component_requires_four_dsos_and_checks_actual_bytes(self):
        self.complete()
        prefix='opt/lumenos/mesa/26.3.1-nv12-r1/'
        names=('lib/libEGL_mesa.so.0.0.0','lib/libgbm.so.1.0.0',
               'lib/libgallium-26.3.1.so','lib/gbm/dri_gbm.so')
        records={}
        for name in names:
            path=self.put(prefix+name,ELF)
            records[name]={'bytes':len(ELF),'sha256':PROFILE.digest(path)}
        state={'id':'mesa-26.3.1-nv12-r1','prefix':'/'+prefix.rstrip('/'),
               'archive_sha256':'71de3e04dac44500128e1d004bad4f394394c05b18548c71cd9fe9ca5d0ae8ee',
               'files':records,'symlinks':{}}
        lock=json.loads((REPO/'build/locks/mesa.json').read_text())
        state.update(schema=1,state='installed',archive_bytes=lock['archive_bytes'],
                     default_profile='stock',qualification=lock['qualification'],
                     license_manifest_sha256=PROFILE.MESA_POLICY.license_manifest_sha256(lock['license_files']))
        for key in ('version','source_sha256','extra_commit','patch_sha256'):state[key]=lock[key]
        for name,record in lock['license_files'].items():
            data=(REPO/'licenses/mesa-26.3.1'/name).read_bytes()
            dest='share/licenses/mesa/'+name
            self.put(prefix+dest,data);records[dest]=record
        for name in ('mesa.json',prefix+'component.json'):
            self.put(name,json.dumps(state).encode())
        self.assertEqual(self.inspect(mesa_component=self.root/'mesa.json')['mesa']['id'],state['id'])
        # A Mesa default is accepted only with the automatic stock fallback wired in.
        self.put('etc/lumenos/graphics-profile',b'mesa-26.3.1-nv12-r1\n')
        self.put('etc/systemd/system/lumenos-compositor.service',b'[Unit]\nDescription=x\n')
        self.put('etc/systemd/system/lumenos-graphics-fallback.service',b'[Service]\nExecStart=/usr/local/sbin/lumenos-graphics-fallback run\n')
        with self.assertRaisesRegex(ValueError,'OnFailure'):self.inspect(mesa_component=self.root/'mesa.json')
        self.put('etc/systemd/system/lumenos-compositor.service',b'[Unit]\nOnFailure=lumenos-graphics-fallback.service\n')
        self.assertEqual(self.inspect(mesa_component=self.root/'mesa.json')['mesa']['id'],state['id'])
        self.put('etc/lumenos/graphics-profile',b'llvmpipe\n')
        with self.assertRaisesRegex(ValueError,'graphics default'):self.inspect(mesa_component=self.root/'mesa.json')
        self.put('etc/lumenos/graphics-profile',b'stock\n')
        spec=importlib.util.spec_from_file_location('profile_dependency_fixture',REPO/'image/audit-mesa-dependencies.py')
        policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
        report={'schema':1,'status':'static-dependency-version-pass','target_ELF_executed':False,
                'DRM_or_GPU_opened':False,'dynamic_symbol_resolution_checked':False,
                'loader_cache_and_hwcaps_modeled':False,'mesa_receipt_sha256':policy.receipt_digest(state),
                'objects':[{'path':prefix+n,**records[n],'providers':{},'required_versions':{}}for n in names]}
        dep=self.put('usr/lib/dependency.so',ELF)
        report['objects'].append({'path':'usr/lib/dependency.so','bytes':len(ELF),'sha256':PROFILE.digest(dep),
                                  'providers':{},'required_versions':{}})
        report['objects'][0]['providers']={'dependency.so':'usr/lib/dependency.so'}
        self.put('dependency.json',json.dumps(report).encode())
        args={'mesa_component':self.root/'mesa.json','mesa_dependencies':self.root/'dependency.json'}
        self.assertEqual(self.inspect(**args)['mesa_static_dependencies']['status'],'static-dependency-version-pass')
        dep.write_bytes(ELF+b'changed')
        with self.assertRaisesRegex(ValueError,'differs from actual image'):self.inspect(**args)
        dep.write_bytes(ELF)
        (self.root/prefix/names[0]).write_bytes(b'changed')
        with self.assertRaises(ValueError):self.inspect(mesa_component=self.root/'mesa.json')
        state['files']={};self.put('mesa.json',json.dumps(state).encode())
        with self.assertRaisesRegex(ValueError,'four'):self.inspect(mesa_component=self.root/'mesa.json')

    def test_dim_component_revalidates_source_bytes_and_rejects_enable_marker(self):
        self.complete()
        spec=importlib.util.spec_from_file_location('dim_packager',REPO/'image/prepare-dim.py')
        dim=importlib.util.module_from_spec(spec);spec.loader.exec_module(dim)
        receipt=dim.install(self.root)
        self.put('dim.json',json.dumps(receipt).encode())
        self.assertEqual(self.inspect(dim_component=self.root/'dim.json')['dim']['state'],'installed-prototype-gated')
        for name,error in (('etc/lumenos/sensors/enable-dim-prototype','provisioned state'),
                           ('run/lumenos/gc520/session','provisioned state'),
                           ('etc/lumenos/media/enable-player-prototype','requires both')):
            path=self.put(name)
            with self.assertRaisesRegex(ValueError,error):
                self.inspect(dim_component=self.root/'dim.json')
            path.unlink()

    def test_gc520_default_is_all_or_nothing(self):
        import os
        self.complete()
        self.assertEqual(self.inspect()['media_activation']['state'],'inactive')
        for marker in PROFILE.MEDIA_MARKERS:
            self.put(marker,b'enabled\n')
        with self.assertRaisesRegex(ValueError,'wiring missing'):
            self.inspect()
        for name,mode in PROFILE.MEDIA_WIRING.items():
            path=self.put(name,b'{"schema": 1, "assets": {}}\n' if name.endswith('.json') else b'x')
            path.chmod(mode)
        with self.assertRaisesRegex(ValueError,'not enabled'):
            self.inspect()
        for link in PROFILE.MEDIA_WANTS:
            path=self.root/link;path.parent.mkdir(parents=True,exist_ok=True)
            path.symlink_to('/etc/systemd/system/'+Path(link).name)
        result=self.inspect()['media_activation']
        self.assertEqual((result['gc520_default'],result['state'],result['hardware_qualified']),
                         (True,'default-on-with-hantro-fallback',False))
        registry=self.put('etc/lumenos/media/assets.json',
                          b'{"schema": 1, "assets": {"chime": {"audio": "/usr/share/lumenos/media/chime.wav"}}}\n')
        registry.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'asset missing from image: chime'):
            self.inspect()
        clip=self.put('usr/share/lumenos/media/chime.wav',b'RIFF')
        clip.chmod(0o666)
        with self.assertRaisesRegex(ValueError,'root-owned regular file: chime'):
            self.inspect()
        clip.chmod(0o644)
        self.assertEqual(self.inspect()['media_activation']['registered_assets'],1)
        self.put(PROFILE.MEDIA_MARKERS[0],b'yes\n')
        with self.assertRaisesRegex(ValueError,'enable marker'):
            self.inspect()

    def test_installed_web_ui_release_is_validated_file_by_file(self):
        import os, sys
        sys.path.insert(0, str(REPO / "tests"))
        import ui_release_fixture
        spec = importlib.util.spec_from_file_location("ui_release_for_profile", REPO / "image/prepare-ui-release.py")
        prep = importlib.util.module_from_spec(spec); spec.loader.exec_module(prep)
        self.complete()
        cache = Path(self.temp.name + "-ui-cache")
        self.addCleanup(lambda: __import__("shutil").rmtree(cache, ignore_errors=True))
        receipt = prep.prepare(ui_release_fixture.build(cache), self.root, cache)
        self.put("ui.json", json.dumps(receipt).encode())
        result = self.inspect(ui_component=self.root / "ui.json")
        self.assertEqual(result["ui"]["state"], "installed")
        paths = {f["path"] for f in result["files"]}
        self.assertIn("opt/lumenos/ui/0.1.0/www/index.html", paths)
        (self.root / "opt/lumenos/ui/0.1.0/www/app.js").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.inspect(ui_component=self.root / "ui.json")

    def test_privileged_helper_must_not_be_group_writable(self):
        self.complete()
        helper = self.root / "usr/local/sbin/mirror-compositor"
        helper.chmod(0o775)
        with self.assertRaisesRegex(ValueError, "non-writable"):
            self.inspect()

    def test_complete_fixture_and_missing_transitive_module(self):
        self.complete()
        self.assertEqual(self.inspect()["kernel_release"], "test")
        self.put("lib/modules/test/modules.dep", (PROFILE.AUDIO_MODULES[0] + ": missing.ko\n").encode())
        with self.assertRaisesRegex(ValueError, "missing.ko"):
            self.inspect()

    def test_generic_vendor_payload_or_secret_refused(self):
        self.complete()
        for name in (PROFILE.NO_GENERIC_FIRMWARE[0], "etc/ssh/ssh_host_ed25519_key",
                     "etc/lumenos/sensors/enable-als-windows-prototype",
                     "etc/lumenos/sensors/enable-motion-prototype"):
            p = self.put(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.inspect()
            p.unlink()

    def test_owner_controlled_services_not_boot_enabled(self):
        self.complete()
        for unit in PROFILE.DEFAULT_OFF_UNITS:
            for wants in ("multi-user.target.wants", "default.target.wants"):
                p = self.root / "etc/systemd/system" / wants / unit
                p.parent.mkdir(parents=True, exist_ok=True)
                p.symlink_to("/etc/systemd/system/" + unit)
                with self.subTest(unit=unit, wants=wants), self.assertRaisesRegex(ValueError, "enabled at boot"):
                    self.inspect()
                p.unlink()
        self.inspect()

    def test_retired_motion_sensor_refused(self):
        self.complete()
        for name in PROFILE.RETIRED_FILES:
            p = self.put(name)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "retired component"):
                self.inspect()
            p.unlink()
        self.inspect()

    def test_build_script_does_not_enable_owner_controlled_services(self):
        text = (REPO / "image/build-image.sh").read_text()
        enables = []
        for block in text.split("systemctl enable")[1:]:
            lines = []
            for line in block.splitlines():
                lines.append(line)
                if not line.rstrip().endswith("\\"):
                    break
            enables += " ".join(lines).replace("\\", " ").split()
        self.assertIn("lumenos-web.service", enables)
        for unit in PROFILE.DEFAULT_OFF_UNITS:
            self.assertNotIn(unit, enables)

    def test_missing_gpu_component_and_invalid_dtb_refuse(self):
        self.complete()
        self.put("dtb", b"bad")
        with self.assertRaisesRegex(ValueError, "DTB"):
            self.inspect()
        (self.root / PROFILE.GPU_FILES[1]).unlink()
        with self.assertRaises(FileNotFoundError):
            self.inspect()


if __name__ == "__main__":
    unittest.main()
