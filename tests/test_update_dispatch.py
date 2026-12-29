"""Persistent scheduled policy under new/old root images, with a synthetic filesystem."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SOURCE=Path(__file__).resolve().parents[1]/'services/lumenos-update/update-dispatch'
loader=importlib.machinery.SourceFileLoader('persistent_update_dispatch',str(SOURCE))
spec=importlib.util.spec_from_loader(loader.name,loader)
D=importlib.util.module_from_spec(spec); loader.exec_module(D)


class UpdateDispatch(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory(); self.addCleanup(work.cleanup)
        self.root=Path(work.name); self.root.chmod(0o700)
        base=os.open(self.root,os.O_PATH|os.O_DIRECTORY)
        try: self.files=D.Files(base,os.geteuid())
        finally: os.close(base)
        self.addCleanup(self.files.close)
        self.write(D.TEMPLATE,SOURCE.read_bytes())
    def write(self,path,raw,mode=0o644):
        p=self.root/path.lstrip('/'); p.parent.mkdir(parents=True,exist_ok=True)
        parent=p.parent
        while parent!=self.root: parent.chmod(0o755); parent=parent.parent
        p.write_bytes(raw); p.chmod(mode); return p
    def test_install_preserves_consent_copies_guard_and_dropins_to_persistent_etc(self):
        config=self.write('/etc/lumenos/update.conf',b'UI_AUTO_INSTALL=1\nOS_AUTO_INSTALL=0\n')
        D.install(self.files)
        D.install(self.files,verify_only=True)
        guard=self.root/D.TARGET.lstrip('/')
        self.assertEqual(guard.read_bytes(),SOURCE.read_bytes())
        self.assertEqual(stat.S_IMODE(guard.stat().st_mode),0o755)
        inode=guard.stat().st_ino
        D.install(self.files)
        self.assertNotEqual(guard.stat().st_ino,inode,'identical lower bytes are copied up atomically')
        self.assertEqual(config.read_bytes(),b'UI_AUTO_INSTALL=1\nOS_AUTO_INSTALL=0\n')
        for component,unit in (('ui','lumenos-update'),('os','lumenos-os-update')):
            path=self.root/'etc/systemd/system'/ (unit+'.service.d/50-owner-automatic-policy.conf')
            self.assertEqual(path.read_text(),'[Service]\nExecStart=\nExecStart='+D.TARGET+' '+component+'\n')
    def test_foreign_wrapper_and_dropin_are_never_replaced(self):
        for path in (D.TARGET,'/etc/systemd/system/lumenos-update.service.d/50-owner-automatic-policy.conf'):
            foreign=self.write(path,b'owner custom policy\n',0o755 if path==D.TARGET else 0o644)
            before=foreign.stat().st_ino
            with self.assertRaises(D.Refused): D.install(self.files)
            self.assertEqual(foreign.read_bytes(),b'owner custom policy\n'); self.assertEqual(foreign.stat().st_ino,before)
            foreign.unlink()
    def test_old_updater_only_checks_new_updater_obeys_schedule_and_fd_is_exact(self):
        for component in ('ui','os'):
            for source,command in ((b'print("old version")\n','check'),
                (b'SCHEDULE_POLICY = "lumenos-explicit-auto-v1"\n','scheduled')):
                self.write(D.UPDATERS[component],source,0o755)
                def run(argv,**kw):
                    self.assertEqual(argv[1:5],['-I','-B','-X','pycache_prefix=/dev/null'])
                    self.assertEqual(argv[6],command)
                    self.assertEqual(argv[7:],['--component','ui']if component=='ui'else [])
                    self.assertEqual(kw['env'],{'PATH':'/usr/bin:/usr/local/sbin','LC_ALL':'C'})
                    fd=kw['pass_fds'][0]
                    self.assertEqual(os.read(fd,1024),source)
                    with self.assertRaises(OSError): os.write(fd,b'mutate')
                    self.assertTrue(kw['close_fds'])
                    return subprocess.CompletedProcess(argv,0)
                self.assertEqual(D.dispatch(self.files,component,run),0)
    def test_real_old_image_dispatch_never_runs_apply(self):
        raw = b'import sys\nassert sys.argv[1:] == ["check", "--component", "ui"]\n'
        self.write(D.UPDATERS['ui'],raw,0o755)
        self.assertEqual(D.dispatch(self.files,'ui'),0)
        current = b'SCHEDULE_POLICY="lumenos-explicit-auto-v1"\nimport sys\nassert sys.argv[1:] == ["scheduled", "--component", "ui"]\n'
        self.write(D.UPDATERS['ui'],current,0o755)
        self.assertEqual(D.dispatch(self.files,'ui'),0)

    def test_reviewed_legacy_argument_parsers_receive_only_supported_check(self):
        fixtures=SOURCE.parents[2]/'tests/fixtures/update-policy'
        for component in ('ui','os'):
            raw=(fixtures/(component+'-legacy-arguments.py')).read_bytes()
            self.write(D.UPDATERS[component],raw,0o755)
            self.assertEqual(D.command_for(raw),'check')
            self.assertEqual(D.dispatch(self.files,component),0)

    def test_unknown_capability_and_nonliteral_are_refused(self):
        for raw in (b'SCHEDULE_POLICY="v2"',b'SCHEDULE_POLICY=f()',
                    b'SCHEDULE_POLICY="lumenos-explicit-auto-v1"\nSCHEDULE_POLICY="lumenos-explicit-auto-v1"',b'broken !!!'):
            with self.assertRaises(D.Refused): D.command_for(raw)
        with self.assertRaises(D.Refused): D.dispatch(self.files,'arbitrary')
    def test_symlink_hardlink_fifo_writable_sources_refuse_without_leaking_fds(self):
        path=self.write(D.UPDATERS['ui'],b'print("old")\n',0o755)
        before=set(os.listdir('/proc/self/fd'))
        for kind in ('symlink','hardlink','fifo','writable'):
            path.unlink()
            if kind=='symlink':path.symlink_to(self.root/D.TEMPLATE.lstrip('/'))
            elif kind=='hardlink':os.link(self.root/D.TEMPLATE.lstrip('/'),path)
            elif kind=='fifo':os.mkfifo(path)
            else:path.write_bytes(b'print("bad")');path.chmod(0o666)
            with self.assertRaises(D.Refused):D.dispatch(self.files,'ui')
        self.assertEqual(set(os.listdir('/proc/self/fd')),before)
    def test_publication_error_cleans_temp_and_keeps_existing_bytes(self):
        target=self.write(D.TARGET,SOURCE.read_bytes(),0o755)
        with patch.object(D.os,'replace',side_effect=OSError('injected')):
            with self.assertRaises(OSError):D.install(self.files)
        self.assertEqual(target.read_bytes(),SOURCE.read_bytes())
        self.assertEqual(list(target.parent.glob('.update-policy-*')),[])
