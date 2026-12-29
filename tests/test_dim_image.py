"""Dim source/package/liveness faults with regular files; no camera/backlight/units."""
import importlib.machinery
import importlib.util
import json
import datetime
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

REPO=Path(__file__).resolve().parents[1]
def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(REPO/path))
    spec=importlib.util.spec_from_loader(name,loader)
    m=importlib.util.module_from_spec(spec);loader.exec_module(m);return m
DIM=load('dim_source','services/lumenos-dim/lumenos-dim.py')
CAM=load('dim_cam','services/lumenos-dim/lumenos-presence-cam.py')
PREP=load('dim_prepare','image/prepare-dim.py')


class DimImage(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        with patch.dict(os.environ,{},clear=True):
            self.cfg=DIM.load_conf(str(REPO/'services/lumenos-dim/dim.conf'))
        self.cfg.update(PRESENCE_FILE=str(self.root/'presence'),SOURCE_HEARTBEAT_FILE=str(self.root/'health'),
                        SETTINGS_FILE=str(self.root/'settings.json'),MANUAL_WAKE_FILE=str(self.root/'manual.json'),AMBIENT_FILE=str(self.root/'ambient-dark'))

    def test_real_config_inline_comments_are_numeric(self):
        self.assertEqual(float(self.cfg['FULL_PCT']),100)
        self.assertEqual(self.cfg['BACKLIGHT_PATH'],'auto')

    def test_bad_numeric_config_refuses(self):
        for value in ('nan','inf','-1','bad'):
            with patch.dict(os.environ,{'POLL_MS':value}),self.assertRaises(ValueError):
                DIM.load_conf(str(REPO/'services/lumenos-dim/dim.conf'))

    def test_missing_invalid_or_dead_feeder_stays_full(self):
        self.assertEqual(DIM.presence_mode(self.cfg,1000,100),'full')
        (self.root/'presence').write_text('800')
        for value in ('nan','inf','bad','90','101'):
            (self.root/'health').write_text(value)
            self.assertEqual(DIM.presence_mode(self.cfg,1000,100),'full')

    def test_live_stillness_dims_but_motion_wakes(self):
        (self.root/'health').write_text('99')
        for timestamp,mode in ((999,'full'),(945,'predim'),(900,'off'),(1100,'full')):
            (self.root/'presence').write_text(str(timestamp))
            self.assertEqual(DIM.presence_mode(self.cfg,1000,100),mode)

    def quiet(self, **changes):
        value={'enabled':True,'start':'22:00','end':'06:30','allowManualWake':False}
        value.update(changes)
        return {'quietHours':value}

    def test_quiet_hours_boundaries_midnight_and_same_day(self):
        for start,end,values in (
            ('22:00','06:30',{'21:59':False,'22:00':True,'23:59':True,'00:00':True,'06:29':True,'06:30':False}),
            ('09:00','17:00',{'08:59':False,'09:00':True,'16:59':True,'17:00':False}),
            ('22:00','22:00',{'22:00':False,'00:00':False}),
        ):
            for clock,want in values.items():
                with self.subTest(start=start,end=end,clock=clock):
                    date=datetime.datetime.fromisoformat('2026-12-06T'+clock)
                    self.assertEqual(DIM.quiet_window(self.quiet(start=start,end=end),date) is not None,want)

    def test_bad_quiet_hours_keep_normal_policy(self):
        date=datetime.datetime(2026,12,6,23,0)
        for settings in ({}, {'quietHours':None},self.quiet(enabled=False),self.quiet(enabled='true'),
                         self.quiet(start='24:00'),self.quiet(end='6:30'),self.quiet(end='06:60'),
                         self.quiet(start='xx:00'),self.quiet(end=7)):
            with self.subTest(settings=settings):
                self.assertIsNone(DIM.quiet_window(settings,date))

    def test_quiet_hours_override_motion_and_dead_feeder_and_reload_live(self):
        date=datetime.datetime(2026,12,6,23,0);now=date.timestamp()
        settings=self.root/'settings.json'
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'full')
        settings.write_text(json.dumps(self.quiet()))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'off')
        (self.root/'health').write_text('100');(self.root/'presence').write_text(str(now))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'off')
        settings.write_text(json.dumps(self.quiet(enabled=False)))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'full')

    def test_night_clock_caps_brightness_but_still_sleeps_and_never_fails_full(self):
        date=datetime.datetime(2026,12,6,23,0);now=date.timestamp()
        (self.root/'settings.json').write_text(json.dumps(self.quiet(nightClock=True,end='08:00')))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'quiet')          # dead feeder: dim, not full
        (self.root/'health').write_text('100');(self.root/'presence').write_text(str(now))
        state=DIM.display_state(self.cfg,now,100,date)
        self.assertEqual((state['mode'],state['awake'],state['quiet']),('quiet',True,True))   # motion does not brighten
        (self.root/'presence').write_text(str(now-50))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'quiet')          # no pre-dim step at night
        (self.root/'presence').write_text(str(now-3600))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'off')            # stillness still powers off
        morning=datetime.datetime(2026,12,7,8,0)
        (self.root/'presence').write_text(str(morning.timestamp()))
        self.assertEqual(DIM.display_mode(self.cfg,morning.timestamp(),100,morning),'full')
        with self.assertRaises(ValueError):
            with patch.dict(os.environ,{'QUIET_PCT':'0'}): DIM.load_conf('/nonexistent')

    def test_dark_room_and_short_idle_route_through_the_same_quiet_level(self):
        date=datetime.datetime(2026,12,6,14,0);now=date.timestamp()
        settings=self.root/'settings.json';ambient=self.root/'ambient-dark'
        settings.write_text(json.dumps({'idleSleepSec':1800,'quietIdleSec':300}))
        ambient.write_text('1')
        self.assertEqual(DIM.display_state(self.cfg,now,100,date)['quietReason'],None)   # dead feeder: full
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'full')
        (self.root/'health').write_text('100');(self.root/'presence').write_text(str(now))
        state=DIM.display_state(self.cfg,now,100,date)
        self.assertEqual((state['mode'],state['quiet'],state['quietReason']),('quiet',True,'dark'))  # motion does not brighten
        ambient.write_text('0')
        self.assertEqual(DIM.display_state(self.cfg,now,100,date)['mode'],'full')
        for age,mode,reason in ((299,'full',None),(300,'quiet','idle'),(1795,'quiet','idle'),(1800,'off','idle')):
            (self.root/'presence').write_text(str(now-age))
            state=DIM.display_state(self.cfg,now,100,date)
            self.assertEqual((state['mode'],state['quietReason']),(mode,reason))
        ambient.write_text('1');(self.root/'presence').write_text(str(now-1800))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'off')                 # dark and still: off
        (self.root/'presence').write_text(str(now))
        settings.write_text(json.dumps({'quietWhenDark':False}))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'full')
        settings.write_text(json.dumps(self.quiet(start='13:00',end='15:00')))
        state=DIM.display_state(self.cfg,now,100,date)                                  # clock window wins: dark style
        self.assertEqual((state['mode'],state['quietReason']),('off','hours'))
        for bad in ('nan','bad','2'):
            ambient.write_text(bad);settings.write_text('{}')
            self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'full')

    def test_ambient_gate_needs_a_held_reading_and_two_thresholds(self):
        gate=CAM.AmbientGate(8,16,3)
        self.assertFalse(gate.update(5,0));self.assertFalse(gate.update(5,2.9));self.assertFalse(gate.dark)
        self.assertFalse(gate.update(12,3))                       # interrupted: the hold restarts
        self.assertFalse(gate.update(5,4));self.assertTrue(gate.update(5,7));self.assertTrue(gate.dark)
        self.assertFalse(gate.update(12,8));self.assertFalse(gate.update(12,20));self.assertTrue(gate.dark)  # between thresholds
        self.assertFalse(gate.update(40,21));self.assertTrue(gate.update(40,24));self.assertFalse(gate.dark)
        with self.assertRaises(ValueError):CAM.AmbientGate(16,8,3)

    def test_settings_faults_do_not_disable_fail_bright_or_block_on_fifo(self):
        path=self.root/'settings.json'
        for content in ('bad','[]','x'*16385):
            path.write_text(content)
            self.assertEqual(DIM.display_mode(self.cfg,1000,100),'full')
        path.unlink();os.mkfifo(path)
        self.assertEqual(DIM.display_mode(self.cfg,1000,100),'full')
        path.unlink();path.symlink_to(self.root/'missing')
        self.assertEqual(DIM.display_mode(self.cfg,1000,100),'full')

    def test_idle_setting_changes_timeout_without_restart(self):
        (self.root/'health').write_text('100');(self.root/'presence').write_text('970')
        path=self.root/'settings.json'
        for value,want in ((20,'off'),(60,'full'),(0,'full'),(True,'full'),('20','full')):
            path.write_text(json.dumps({'idleSleepSec':value}))
            self.assertEqual(DIM.display_mode(self.cfg,1000,100),want)

    def test_manual_wake_requires_opt_in_and_explicit_trusted_event(self):
        date=datetime.datetime(2026,12,6,23,0);now=date.timestamp()
        path=self.root/'settings.json';path.write_text(json.dumps(self.quiet(allowManualWake=True)))
        self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'off')
        with patch.object(DIM,'manual_wake_active',return_value=True):
            self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'full')
            path.write_text(json.dumps(self.quiet()))
            self.assertEqual(DIM.display_mode(self.cfg,now,100,date),'off')

    def test_manual_wake_binds_boot_type_window_and_bounded_lease(self):
        date=datetime.datetime(2026,12,6,23,0);now=date.timestamp()
        with open('/proc/sys/kernel/random/boot_id') as f:boot=f.read().strip()
        base={'boot_id':boot,'type':'tap','ts':now-1,'ts_mono':99}
        window=DIM.quiet_window(self.quiet(),date)
        cases=[({},True),({'type':'presence'},False),({'boot_id':'old'},False),
               ({'ts_mono':70},False),({'ts_mono':101},False),({'ts':now+1},False),
               ({'ts':now-3600},False),({'ts_mono':True},False)]
        for changes,want in cases:
            with patch.object(DIM,'read_json_file',return_value=dict(base,**changes)):
                self.assertEqual(DIM.manual_wake_active(self.cfg,window,now,100),want)

    def test_quiet_startup_never_flashes_full(self):
        for name,value in (('max_brightness','100'),('brightness','37'),('bl_power','0')):
            (self.root/name).write_text(value)
        cfg=dict(self.cfg,BACKLIGHT_PATH=str(self.root))
        with patch.object(DIM,'load_conf',return_value=cfg),patch.object(DIM,'display_state',return_value={'mode':'off','faceSleep':{'mode':'pass'}}), \
             patch.object(DIM.signal,'signal'),patch.object(DIM.time,'sleep',side_effect=KeyboardInterrupt), \
             patch.object(sys,'argv',['dim']),self.assertRaises(KeyboardInterrupt):
            DIM.main()
        self.assertEqual((self.root/'brightness').read_text(),'0')
        self.assertEqual((self.root/'bl_power').read_text(),'4')

    def test_restore_uses_configured_backlight_not_shell_first_entry(self):
        (self.root/'max_brightness').write_text('100');(self.root/'brightness').write_text('0')
        (self.root/'bl_power').write_text('4')
        cfg=dict(self.cfg,BACKLIGHT_PATH=str(self.root))
        with patch.object(DIM,'load_conf',return_value=cfg),patch.object(sys,'argv',['dim','--restore']):
            DIM.main()
        self.assertEqual((self.root/'brightness').read_text(),'100')
        self.assertEqual((self.root/'bl_power').read_text(),'0')

    def test_camera_cannot_fall_back_to_raw_sensor(self):
        with patch.object(CAM,'DEV','/dev/video0'),self.assertRaisesRegex(ValueError,'loopback'):
            CAM.main()

    def _capture(self,scripts,wait,retry=0.2):
        """Run start_capture over real child processes, one script per attempt."""
        import subprocess
        procs=[]
        def popen(cmd,**kw):
            p=subprocess.Popen([sys.executable,'-I','-c',scripts.pop(0)],**kw);procs.append(p);return p
        t=time.monotonic();got=CAM.start_capture(['gst'],48*36,wait,retry,popen=popen)
        return got,time.monotonic()-t,procs

    def test_camera_startup_retries_until_a_frame_then_streams(self):
        frames='import sys,time;sys.stdout.buffer.write(bytes(range(48))*36*2);sys.stdout.flush();time.sleep(30)'
        (proc,first),took,procs=self._capture(['raise SystemExit(255)','raise SystemExit(255)',frames],10)
        try:
            self.assertIs(proc,procs[2]);self.assertEqual(first,bytes(range(48))*36)
            self.assertEqual([p.returncode for p in procs[:2]],[255,255]);self.assertTrue(procs[0].stdout.closed)
            self.assertEqual(proc.stdout.read(48*36),bytes(range(48))*36,'the stream continues after the first frame')
        finally:CAM._reap(proc)
        self.assertIsNotNone(proc.returncode)

    def test_camera_startup_bounds_a_capture_that_stays_silent(self):
        (proc,first),took,procs=self._capture(['import time;time.sleep(60)']*20,1.0)
        self.assertIsNone(proc);self.assertIsNone(first);self.assertLess(took,4)
        self.assertTrue(procs and all(p.returncode is not None for p in procs),'every attempt is reaped')

    def test_camera_startup_bounds_partial_frame_then_hang(self):
        part='import sys,time;sys.stdout.buffer.write(bytes(100));sys.stdout.flush();time.sleep(60)'
        (proc,first),took,procs=self._capture([part]*20,1.0)
        self.assertIsNone(proc);self.assertLess(took,4);self.assertTrue(all(p.returncode is not None for p in procs))

    def test_camera_startup_accumulates_short_reads(self):
        chunks='import sys,time\nfor i in range(36):\n sys.stdout.buffer.write(bytes([i])*48);sys.stdout.flush();time.sleep(0.005)\ntime.sleep(30)'
        (proc,first),took,procs=self._capture([chunks],10)
        try:self.assertEqual(first,b''.join(bytes([i])*48 for i in range(36)))
        finally:CAM._reap(proc)

    def test_initial_ambient_failure_after_startup_reaps_capture(self):
        import subprocess
        procs=[]
        def started(pipeline,fsz):
            p=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(60)'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            procs.append(p);return p,bytes(fsz)
        def write(ts,path=None,text=None):return path!=CAM.AFILE
        with patch.object(CAM,'start_capture',started),patch.object(CAM,'write_presence',write),\
             patch.object(CAM,'HFILE',str(self.root/'h')),patch.object(CAM,'SFILE',str(self.root/'s')),\
             patch.object(CAM,'AFILE',str(self.root/'a')),patch.object(CAM.signal,'signal'):
            with self.assertRaisesRegex(RuntimeError,'ambient'):CAM.main()
        self.assertIsNotNone(procs[0].returncode,'capture child reaped');self.assertTrue(procs[0].stdout.closed)

    def test_camera_startup_rejects_unbounded_settings(self):
        for wait,retry in ((-1,2),(601,2),(30,0),(float('nan'),2)):
            with self.assertRaises(ValueError):CAM.start_capture(['gst'],4,wait,retry,popen=None)

    def test_camera_startup_stop_signal_reaps_capture(self):
        import subprocess
        procs=[]
        def popen(cmd,**kw):
            p=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(60)'],**kw);procs.append(p);return p
        with patch.object(CAM.select,'select',side_effect=SystemExit(0)),self.assertRaises(SystemExit):
            CAM.start_capture(['gst'],4,30,2,popen=popen)
        self.assertIsNotNone(procs[0].returncode);self.assertTrue(procs[0].stdout.closed)

    def test_root_source_scalars_are_readable_to_ui_but_not_writable(self):
        path=self.root/'presence'
        previous=os.umask(0o077)
        try:
            self.assertTrue(CAM.write_presence(1000,str(path)))
        finally:
            os.umask(previous)
        self.assertEqual(path.stat().st_mode&0o777,0o644)
        self.assertEqual(DIM.read_scalar(path),1000)
        bad=self.root/'not-a-directory';bad.write_text('file')
        self.assertFalse(CAM.write_presence(1000,str(bad/'presence')))

    def test_packaged_units_gated_no_shared_runtime_deletion_or_restart_loop(self):
        receipt=PREP.install(self.root)
        for name,record in receipt['files'].items():
            self.assertEqual((self.root/name).stat().st_mode&0o777,record['mode'])
        for unit,marker in (('lumenos-dim','enable-dim-prototype'),('lumenos-presence-cam','enable-presence-cam-prototype')):
            text=(self.root/'etc/systemd/system'/f'{unit}.service').read_text()
            self.assertIn('ConditionPathExists=/etc/lumenos/sensors/'+marker,text)
            self.assertIn('Restart=no',text);self.assertNotIn('RuntimeDirectory=lumenos',text)
            self.assertFalse((self.root/'etc/lumenos/sensors'/marker).exists())

    def test_packager_refuses_destination_symlink(self):
        (self.root/'opt').symlink_to(self.root/'escape')
        with self.assertRaisesRegex(ValueError,'symlink'):PREP.install(self.root)


if __name__=='__main__':unittest.main()
