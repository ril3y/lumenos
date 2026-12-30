"""Signed OS delta transactions, full fallback, and fatal storage/cancellation faults."""
import copy
import errno
import hashlib
import io
import json
import os
from pathlib import Path
from unittest import mock
import urllib.error
import test_lumenos_os_update as B


class DeltaOs(B.OsUpdate):
    @staticmethod
    def pin(raw):
        return {'bytes':len(raw), 'sha256':hashlib.sha256(raw).hexdigest()}

    def delta_release(self, edit=None, delta_edit=None):
        self.seed = bytes(range(256)) * 1024
        self.literal = b'new exact compressed bytes'
        self.target = self.seed[:123456] + self.literal + self.seed[123456:]
        self.files = {n: (b'unchanged-'+n.encode())*100 for n in self.m.SLOT_FILES}
        self.files['root.img'] = self.target
        active = self.tmp/'userdata/slots/a'
        for name, raw in self.files.items():
            (active/name).write_bytes(self.seed if name=='root.img' else raw)
        old = {'schema':1,'layout':'ab-1','tag':'factory','version':'1.0.0',
               'files':{n:self.pin(self.seed if n=='root.img' else raw) for n,raw in self.files.items()}}
        (active/'slot.json').write_text(json.dumps(old))
        self.recipe = {'schema':1,'algorithm':self.m.D.ALGORITHM,'base':self.pin(self.seed),
                       'target':self.pin(self.target),'pack':self.pin(self.literal),
                       'ops':[{'op':'COPY','dst':0,'offset':0,'bytes':123456},
                              {'op':'DATA','dst':123456,'offset':0,'bytes':len(self.literal)},
                              {'op':'COPY','dst':123456+len(self.literal),'offset':123456,
                               'bytes':len(self.seed)-123456}]}
        if edit: edit(self.recipe)
        raw = self.m.D.canonical(self.recipe)
        stem = 'root.img.from-' + self.pin(self.seed)['sha256']
        self.base = {**self.pin(self.seed), 'recipe':{'file':stem+'.recipe.json',**self.pin(raw)},
                     'pack':{'file':stem+'.literal.pack',**self.pin(self.literal)}}
        delta = {'schema':1,'algorithm':self.m.D.ALGORITHM,'file':'root.img','bases':[self.base]}
        if delta_edit: delta_edit(delta)
        slot = {'schema':1,'layout':'ab-1','tag':'test-1.1.0','version':'1.1.0',
                'files':{n:self.pin(raw) for n,raw in self.files.items()}}
        slot_raw = json.dumps(slot).encode()
        self.channel = {'schema':1,'component':'os','channel':'stable','version':'1.1.0','layout':'ab-1',
                        'tag':slot['tag'],'base_url':B.BASE,'slot':{'url':B.BASE+'slot.json',**self.pin(slot_raw)},
                        'delta':delta}
        self.blobs.update({B.BASE+'slot.json':slot_raw, B.BASE+self.base['recipe']['file']:raw,
                           B.BASE+self.base['pack']['file']:self.literal,
                           **{B.BASE+n:raw for n,raw in self.files.items()}})
        self.resign()
        self.network = []

    def resign(self):
        raw = json.dumps(self.channel).encode()
        self.blobs[B.CHANNEL] = raw
        self.blobs[B.CHANNEL+'.sig'] = self.sign(raw)

    def opener(self, url):
        if hasattr(self, 'network'): self.network.append(url)
        return super().opener(url)

    def assert_result(self):
        self.assertEqual(self.control()['trial'],'b')
        for name, raw in self.files.items():
            self.assertEqual((self.tmp/'userdata/slots/b'/name).read_bytes(),raw)
        self.assertFalse(self.m.delta_scratch().exists())
        self.assertEqual(set(p.name for p in (self.tmp/'userdata/slots/b').iterdir()),
                         set(self.m.SLOT_FILES)|{'slot.json','channel.json','channel.json.sig','origin.json'})

    def test_signed_exact_recipe_and_unchanged_files_stage_identical_target(self):
        self.delta_release()
        self.assertEqual(self.apply(reboot=False),'staged')
        self.assert_result()
        self.assertEqual(self.network,[B.BASE+self.base['recipe']['file'],B.BASE+self.base['pack']['file']])
        doc = self.status_doc()
        self.assertEqual(doc['downloaded_bytes'],self.base['recipe']['bytes']+len(self.literal))
        self.assertEqual(doc['reused_bytes'],len(self.seed)+sum(len(raw) for n,raw in self.files.items() if n!='root.img'))
        self.assertEqual(self.uboot(),'b')
        self.assertEqual(self.boot_ok(),'committed')

    def test_progress_never_counts_reuse_as_network_or_exceeds_its_bound(self):
        self.delta_release()
        snapshots=[]
        original=self.m.U.StatusFile.write
        def save(status):
            snapshots.append(dict(status.doc))
            return original(status)
        with mock.patch.object(self.m.U.StatusFile,'write',save):
            self.assertEqual(self.apply(reboot=False),'staged')
        self.assertTrue(any(d.get('transfer_phase')=='reusing' for d in snapshots))
        for doc in snapshots:
            if doc['bytes_done'] is not None and doc['bytes_total'] is not None:
                self.assertLessEqual(doc['bytes_done'],doc['bytes_total'])
        self.assertEqual(snapshots[-1]['downloaded_bytes'],self.base['recipe']['bytes']+len(self.literal))
        self.assertGreater(snapshots[-1]['reused_bytes'],snapshots[-1]['downloaded_bytes'])

    def test_unsupported_or_malformed_optional_offer_uses_full_without_relaxing_channel(self):
        for value in (None,{'algorithm':'unknown'},{'schema':True},[]):
            with self.subTest(value=value):
                self.delta_release()
                self.channel['delta'] = value; self.resign()
                self.assertEqual(self.apply(reboot=False),'staged')
                self.assert_result()
                self.assertEqual(self.network,[B.BASE+'root.img'])
                self.set_control(self.A.pack(b'a',b'\0',0,1))

    def test_missing_or_wrong_seed_never_attempts_recipe(self):
        for missing in (False,True):
            self.delta_release()
            root = self.tmp/'userdata/slots/a/root.img'
            if missing: root.unlink()
            else: root.write_bytes(b'x'*len(self.seed))
            # Signed base matches recorded seed, but actual seed must be fully hashed.
            self.assertEqual(self.apply(reboot=False),'staged')
            self.assert_result()
            self.assertIn(B.BASE+'root.img',self.network)
            self.set_control(self.A.pack(b'a',b'\0',0,1))

    def test_bad_recipe_pack_or_reconstructed_hash_falls_back_after_cleanup(self):
        for fault in ('recipe','pack','final'):
            self.delta_release()
            if fault in ('recipe','pack'):
                ref = self.base[fault]
                self.blobs[B.BASE+ref['file']] = b'X'*ref['bytes']
                context = mock.patch.object(self.m.D,'apply_recipe',wraps=self.m.D.apply_recipe)
            else:
                real = self.m.D.os.pwrite
                def corrupt(fd, raw, offset):
                    return real(fd,bytes([raw[0]^1])+raw[1:] if '.staging-b/root.img' in os.readlink('/proc/self/fd/'+str(fd)) else raw,offset)
                context = mock.patch.object(self.m.D.os,'pwrite',side_effect=corrupt)
            original = self.opener
            def checked(url):
                if url == B.BASE+'root.img':
                    self.assertFalse(self.m.delta_scratch().exists())
                    self.assertEqual((self.tmp/'userdata/slots/.staging-b/root.img').stat().st_size,0)
                return original(url)
            with context:
                self.assertEqual(self.m.apply(self.conf(),True,False,self.fetch,checked,
                    self.tmp/'allowed_signers',self.systemctl),'staged')
            self.assert_result()
            self.assertIn(B.BASE+'root.img',self.network)
            doc=self.status_doc()
            self.assertIsNotNone(doc['fallback_reason'])
            expected=self.base['recipe']['bytes']+len(self.target)+(len(self.literal) if fault!='recipe' else 0)
            self.assertEqual(doc['downloaded_bytes'],expected)
            self.assertEqual(doc['reused_bytes'],sum(len(raw) for n,raw in self.files.items() if n!='root.img'))
            self.set_control(self.A.pack(b'a',b'\0',0,1))

    def test_invalid_header_or_late_operation_never_writes_before_full_fallback(self):
        for edit in (lambda r:r['ops'][-1].update(dst=1), lambda r:r['target'].update(sha256='0'*64)):
            self.delta_release(edit=edit)
            writes=[]
            real=os.pwrite
            def observe(fd,raw,at):
                writes.append(os.readlink('/proc/self/fd/'+str(fd)))
                return real(fd,raw,at)
            with mock.patch.object(self.m.D.os,'pwrite',side_effect=observe):
                self.assertEqual(self.apply(reboot=False),'staged')
                self.assertFalse(any('.staging-b/root.img' in path for path in writes))
            self.assert_result()
            self.assertIn(B.BASE+'root.img',self.network)
            self.set_control(self.A.pack(b'a',b'\0',0,1))

    def test_storage_error_and_cancellation_never_trigger_full_fallback_or_trial(self):
        for failure in (OSError(errno.ENOSPC,'full'),OSError(errno.EIO,'I/O'),KeyboardInterrupt()):
            self.delta_release()
            before = self.copies()
            with mock.patch.object(self.m.D,'apply_recipe',side_effect=failure):
                with self.assertRaises(type(failure)):
                    self.apply(reboot=False)
            self.assertEqual(self.copies(),before)
            self.assertNotIn(B.BASE+'root.img',self.network)
            self.assertFalse(self.m.delta_scratch().exists())
            self.assertFalse((self.tmp/'userdata/slots/.staging-b').exists())

    def test_zero_byte_output_write_is_fatal_without_full_retry(self):
        self.delta_release()
        with mock.patch.object(self.m.D.os,'pwrite',return_value=0):
            with self.assertRaises(OSError) as caught:self.apply(reboot=False)
        self.assertEqual(caught.exception.errno,errno.EIO)
        self.assertNotIn(B.BASE+'root.img',self.network)
        self.assertIsNone(self.control()['trial'])

    def test_optional_download_storage_failure_does_not_become_network_fallback(self):
        self.delta_release()
        original=self.m.stream
        def full_disk(url,path,*args,**kwargs):
            if path==self.m.delta_scratch()/'pack':
                raise OSError(errno.ENOSPC,'write failed')
            return original(url,path,*args,**kwargs)
        with mock.patch.object(self.m,'stream',side_effect=full_disk):
            with self.assertRaises(OSError):self.apply(reboot=False)
        self.assertNotIn(B.BASE+'root.img',self.network)
        self.assertIsNone(self.control()['trial'])
        self.assertFalse(self.m.delta_scratch().exists())

    def test_missing_optional_object_falls_back_with_same_admitted_context(self):
        self.delta_release()
        original = self.opener
        def missing(url):
            if url==B.BASE+self.base['pack']['file']:
                raise urllib.error.HTTPError(url,404,'missing',{},None)
            return original(url)
        self.assertEqual(self.m.apply(self.conf(),True,False,self.fetch,missing,
            self.tmp/'allowed_signers',self.systemctl),'staged')
        self.assert_result()
        self.assertIn(B.BASE+'root.img',self.network)

    def test_nonmissing_http_errors_on_stable_optional_urls_abort_without_full(self):
        for code in (403,500):
            with self.subTest(code=code):
                self.delta_release()
                original=self.opener
                def refused(url):
                    if url==B.BASE+self.base['pack']['file']:
                        raise urllib.error.HTTPError(url,code,'refused',{},None)
                    return original(url)
                with self.assertRaises(urllib.error.HTTPError):
                    self.m.apply(self.conf(),True,False,self.fetch,refused,
                                 self.tmp/'allowed_signers',self.systemctl)
                self.assertNotIn(B.BASE+'root.img',self.network)
                self.assertIsNone(self.control()['trial'])

    def test_preexisting_delta_scratch_is_cleared_before_optional_download(self):
        self.delta_release()
        scratch=self.m.delta_scratch();scratch.mkdir(mode=0o700,parents=True)
        abandoned=scratch/'abandoned.pack';abandoned.write_bytes(b'old interrupted bytes')
        original=self.opener
        def checked(url):
            if url==B.BASE+self.base['recipe']['file']:
                self.assertFalse(abandoned.exists())
            return original(url)
        self.assertEqual(self.m.apply(self.conf(),True,False,self.fetch,checked,
                         self.tmp/'allowed_signers',self.systemctl),'staged')
        self.assert_result()
        self.assertNotIn(B.BASE+'root.img',self.network)

    def test_overlong_optional_body_is_bounded_and_full_fallback_keeps_attempted_bytes(self):
        self.delta_release()
        recipe=self.base['recipe']
        self.blobs[B.BASE+recipe['file']]=b'X'*(recipe['bytes']+10000)
        self.assertEqual(self.apply(reboot=False),'staged')
        self.assert_result()
        self.assertEqual(self.status_doc()['downloaded_bytes'],recipe['bytes']+1+len(self.target))

    def test_reservation_includes_scratch_and_refuses_before_payload_download(self):
        self.delta_release()
        required=sum(len(raw) for raw in self.files.values())+self.m.SPACE_MARGIN
        free=type('Fs',(),{'f_bavail':required,'f_frsize':1})()
        with mock.patch.object(self.m.os,'statvfs',return_value=free):
            with self.assertRaisesRegex(self.m.UpdateError,'not enough space'):
                self.apply(reboot=False)
        self.assertFalse(self.network)
        self.assertIsNone(self.control()['trial'])

    def test_scratch_cleanup_failure_refuses_full_and_trial(self):
        self.delta_release(edit=lambda r:r['ops'][-1].update(dst=1))
        clear=self.m.clear
        def refuse(path, what):
            if path==self.m.delta_scratch() and path.exists():
                raise self.m.UpdateError('cannot remove scratch')
            return clear(path,what)
        with mock.patch.object(self.m,'clear',side_effect=refuse):
            with self.assertRaisesRegex(self.m.UpdateError,'cannot remove scratch'):
                self.apply(reboot=False)
        self.assertNotIn(B.BASE+'root.img',self.network)
        self.assertIsNone(self.control()['trial'])
