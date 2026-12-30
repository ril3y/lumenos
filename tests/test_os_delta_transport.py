"""Real private-CA optional transfers retain exact context and recheck real policy."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.error
from unittest import mock
import test_developer_transport as B

P, T = B.P, B.T
S, R = B.module('developer_store'), B.module('developer_runtime')


class OptionalContext(B.PrivateHttps):
    def admitted(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for name in ('etc','var','var/lib'):
            (root/name).mkdir(mode=0o700)
        for name in ('stable','dev'):
            B.command('ssh-keygen','-q','-t','ed25519','-N','','-f',str(root/name))
        pub = ' '.join((root/'dev.pub').read_text().split()[:2])
        base = os.open(root,os.O_PATH|os.O_DIRECTORY)
        try: store = S.Store(P,base=base,owner=os.geteuid())
        finally: os.close(base)
        self.addCleanup(store.close)
        endpoint={'url':self.url+'/dev/os-dev.json','key':pub,
                  'ca':{'pem':self.pem,'sha256':hashlib.sha256(B.ssl.PEM_cert_to_DER_cert(self.pem)).hexdigest()}}
        desired={'enabled':True,'components':{'ui':None,'os':endpoint}}
        store.save(desired,0)
        allowed=('lumenos-release namespaces="lumenos-os-update" '+(root/'stable.pub').read_text()).encode()
        ctx=R.Context(P,store,T,'os','https://stable.example/image-stable.json',allowed,lambda *_:None)
        body=json.dumps({'schema':1,'component':'os','channel':'dev','version':'1.1.0-dev.20261230.1',
                         'development':{'schema':1,'revision':1}}).encode()
        path=root/'channel';path.write_bytes(body)
        B.command('ssh-keygen','-Y','sign','-q','-f',str(root/'dev'),'-n','lumenos-os-update-dev',str(path))
        ctx.verify(body,Path(str(path)+'.sig').read_bytes());ctx.accept()
        return ctx,store,desired

    def test_real_private_missing_patch_then_full_uses_same_accepted_context(self):
        ctx,store,_=self.admitted()
        with self.assertRaises(T.OptionalUnavailable):
            list(ctx.optional_chunks(self.url+'/dev/missing',100,lambda *_: (_ for _ in () )))
        self.assertFalse(ctx.failed)
        self.assertTrue(ctx.accepted)
        self.assertEqual(b''.join(ctx.chunks(self.url+'/dev/data',4,lambda *_:None)),b'data')
        self.assertEqual(ctx.identity.role,'developer')

    def test_policy_changed_during_real_missing_request_refuses_full_fallback(self):
        ctx,store,desired=self.admitted()
        original=ctx.private.opener.open
        def changed(*args,**kwargs):
            try:return original(*args,**kwargs)
            except urllib.error.HTTPError:
                store.save({**desired,'enabled':False},1)
                raise
        with mock.patch.object(ctx.private.opener,'open',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'changed|invalid|revision'):
                list(ctx.optional_chunks(self.url+'/dev/missing',100,lambda *_:None))
        self.assertTrue(ctx.failed)
        with self.assertRaises(R.DeveloperError):
            list(ctx.chunks(self.url+'/dev/data',4,lambda *_:None))

    def test_optional_tls_redirect_bounds_and_storage_errors_remain_fatal(self):
        import errno
        for failure in (OSError(errno.ENOSPC,'full'),OSError(errno.EIO,'I/O')):
            transport=self.transport()
            with mock.patch.object(transport.opener,'open',side_effect=failure):
                with self.assertRaises(OSError):list(transport.chunks(self.url+'/dev/data',4,optional=True))
        with self.assertRaises(T.DeveloperError):
            list(self.transport().chunks(self.url+'/dev/redirect',4,optional=True))
        with self.assertRaises(T.OptionalPayloadInvalid):
            list(self.transport().chunks(self.url+'/dev/data',3,optional=True))

    def test_real_private_overlong_optional_body_then_full_keeps_context(self):
        ctx,_,_=self.admitted()
        with self.assertRaises(T.OptionalPayloadInvalid) as caught:
            list(ctx.optional_chunks(self.url+'/dev/data',3,lambda *_:None))
        self.assertEqual(caught.exception.unreported_bytes,4)
        self.assertFalse(ctx.failed)
        self.assertEqual(b''.join(ctx.chunks(self.url+'/dev/data',4,lambda *_:None)),b'data')

    def test_real_private_timeout_allows_only_same_source_full_fallback(self):
        ctx,_,_=self.admitted()
        ctx.private.budget=0.1
        with self.assertRaises(T.OptionalUnavailable):
            list(ctx.optional_chunks(self.url+'/dev/slow-body',100,lambda *_:None))
        self.assertFalse(ctx.failed)
        ctx.private.budget=2
        self.assertEqual(b''.join(ctx.chunks(self.url+'/dev/data',4,lambda *_:None)),b'data')

    def test_nonmissing_http_errors_on_private_optional_urls_invalidate_without_full(self):
        for code in (403,500):
            with self.subTest(code=code):
                ctx,_,_=self.admitted()
                before=self.requests.count('/dev/data')
                with self.assertRaises(T.DeveloperError):
                    list(ctx.optional_chunks(self.url+'/dev/status-'+str(code),100,lambda *_:None))
                self.assertTrue(ctx.failed)
                with self.assertRaises(R.DeveloperError):
                    list(ctx.chunks(self.url+'/dev/data',4,lambda *_:None))
                self.assertEqual(self.requests.count('/dev/data'),before)
