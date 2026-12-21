"""Image wiring: no chroot, service activation, account change or target execution."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('control_image',ROOT/'image/prepare-control.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
class Image(unittest.TestCase):
    def test_api2_without_a_control_component_refuses(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);target=root/'usr/share/lumenos/update/platform.json';target.parent.mkdir(parents=True);target.write_text('{"schema":1,"ui_api":[1,2]}')
            with self.assertRaises(ValueError):P.validate(root,owner=os.getuid())
    @unittest.skipUnless(os.environ.get('LS_CONTROL_DIST'),'set LS_CONTROL_DIST to the reviewed ARM64 helper dist')
    def test_installed_overlay_has_units_core_and_no_per_unit_secrets(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder)/'root';root.mkdir()
            receipt=P.install(root,Path(os.environ['LS_CONTROL_DIST']))
            P.validate(root,receipt,owner=os.getuid())
            self.assertIn('usr/local/lib/lumenos-control/contract.py',receipt['files'])
            self.assertTrue((root/'etc/systemd/system/multi-user.target.wants/lumenos-control.service').is_symlink())
            self.assertFalse((root/'etc/lumenos/control.json').exists());self.assertFalse((root/'var/lib/lumenos-control/control.sqlite').exists())
            with self.assertRaises(ValueError):P.install(root,Path(os.environ['LS_CONTROL_DIST']))
            payload=root/'usr/local/lib/lumenos-control/contract.py';payload.write_bytes(payload.read_bytes()+b'\n# changed')
            with self.assertRaises(ValueError):P.validate(root,receipt,owner=os.getuid())
    @unittest.skipUnless(os.environ.get('LS_CONTROL_DIST'),'reviewed ARM64 helper dist required')
    def test_symlink_destination_refuses_before_first_write(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder)/'root';root.mkdir();(root/'usr').symlink_to(Path(folder))
            with self.assertRaises(ValueError):P.install(root,Path(os.environ['LS_CONTROL_DIST']))
            self.assertFalse((Path(folder)/'local').exists())
