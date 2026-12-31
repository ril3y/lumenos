"""Face pages, schedules and motion (face-pages spec section 8 over 1-7): schema-2 vectors, normalization,
page selection, storage (no UPDATE on GET, upgrade refusal, revert), delivery negotiation and projections,
preview, sizes end to end. Synthetic data, loopback/Unix only, fake clocks."""
import asyncio
import copy
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from http.server import ThreadingHTTPServer
from threading import Thread
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server';FIX=ROOT/'tests/fixtures/face'
def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(path));spec=importlib.util.spec_from_loader(name,loader)
    module=importlib.util.module_from_spec(spec);loader.exec_module(module);return module
F=load('pages_face',BASE/'face.py')
C=load('pages_contract',ROOT/'services/lumenos-control/contract.py')
WEB=load('pages_web',ROOT/'services/lumenos-kiosk/lumenos-web')
try:
    import aiohttp
    from aiohttp import web
    from aiohttp.test_utils import TestClient,TestServer
    sys.path.insert(0,str(BASE));R=load('pages_runtime',BASE/'runtime.py')
except ImportError:
    if os.environ.get('LUMENOS_REQUIRE_TRANSPORT')=='1':raise
    aiohttp=None

def fixture(name):return json.loads((FIX/name).read_text())
THREE=fixture('pages/valid/three-pages.json');LIMITS=fixture('pages/valid/limits.json')
DEFAULT=fixture('valid/default.json');CYCLE=fixture('valid/cycle-motion.json');DEFAULT2=fixture('pages/migrated/default.json')
def doc(value):return copy.deepcopy(value)
def patched(value,ops):
    for op in ops:
        parts=[p.replace('~1','/').replace('~0','~')for p in op['path'].split('/')[1:]];parent=value
        for p in parts[:-1]:parent=parent[int(p)]if isinstance(parent,list)else parent[p]
        key=parts[-1]
        if isinstance(parent,list):
            if op['op']=='add':parent.insert(len(parent)if key=='-'else int(key),copy.deepcopy(op['value']))
            elif op['op']=='remove':del parent[int(key)]
            else:parent[int(key)]=copy.deepcopy(op['value'])
        elif op['op']=='remove':del parent[key]
        else:parent[key]=copy.deepcopy(op['value'])
    return value
def outcome(value):
    try:F.validate(value)
    except F.Refused as e:return {'error':e.code,'at':e.at}
def rule_cases():
    for path in sorted((FIX/'rules').glob('*.json')):
        v=json.loads(path.read_text());face=fixture(v['face'])
        for c in v['cases']:yield path.name,c['name'],face,c.get('rules',v.get('rules',face['rules'])),c
EPOCH={'mon-0930':1797863400,'tue-2300':1797998400,'wed-0630':1798025400,'wed-1200':1798045200} # America/New_York, December 2026
NY='America/New_York'

class Vectors(unittest.TestCase):
    def test_pinned_schema_and_default(self):
        self.assertEqual(F.PAGES_SCHEMA,fixture('face-pages.schema.json'))
        self.assertEqual(F.DEFAULT_PAGES,DEFAULT2);self.assertEqual(F.resolve(None),DEFAULT2);self.assertIsNot(F.resolve(None),F.DEFAULT_PAGES)
        self.assertEqual(F.DEFAULT_RULES,DEFAULT2['rules'])
        self.assertEqual((F.MAX_BYTES2,F.MAX_PAGES,F.TOTAL_CONTAINERS,F.TOTAL_PLACEMENTS,F.MAX_WINDOWS),(49152,6,60,90,12))
    def test_valid_documents(self):
        names=sorted(p.name for p in (FIX/'pages/valid').glob('*.json'));self.assertEqual(names,['limits.json','motion-home.json','three-pages.json'])
        for name in names:
            value=fixture('pages/valid/'+name);self.assertEqual(F.validate(value),value);self.assertEqual(F.normalize(value),value)
        self.assertGreater(len(F.canonical(LIMITS).encode()),16384)
        self.assertEqual(F.warnings(THREE),[{'warning':'keep_clear_crossed','at':'pages[0].containers[2]'}])
        home=fixture('pages/valid/motion-home.json');self.assertEqual(home['rules']['motion']['page'],'home') # spec 8.9: Home may be the motion page
        self.assertEqual(F.warnings(home),F.warnings(THREE))
        bad=doc(home);bad['rules']['windows'][0]['page']='home'
        with self.assertRaises(F.Refused)as cm:F.validate(bad)
        self.assertEqual((cm.exception.code,cm.exception.at),('face_rule_invalid','rules.windows[0].page')) # windows still exclude Home
    def test_every_invalid_vector_gives_exactly_expect(self):
        names=[]
        for path in sorted((FIX/'pages/invalid').glob('*.json')):
            v=json.loads(path.read_text());names.append(path.name)
            with self.subTest(path.name):self.assertEqual(outcome(patched(fixture('pages/valid/%s.json'%v['base']),v['patch'])),v['expect'])
        self.assertEqual(len(names),71)
        codes={json.loads((FIX/'pages/invalid'/n).read_text())['expect']['error']for n in names}
        self.assertTrue({'face_page_invalid','face_page_duplicate','face_home_required','face_rule_invalid','face_page_slot_missing','face_limit','face_too_large'}<=codes,codes)
    def test_every_schema1_fixture_migrates_and_projects_back(self):
        names=sorted(p.name for p in (FIX/'valid').glob('*.json'));self.assertEqual(names,sorted(p.name for p in (FIX/'pages/migrated').glob('*.json')))
        for name in names:
            one=fixture('valid/'+name);two=fixture('pages/migrated/'+name)
            self.assertEqual(F.normalize(one),two);self.assertEqual(F.upgrade(one),two);self.assertEqual(F.validate(two),two)
            self.assertEqual(F.project(two,'home'),one) # API3 sees exactly the schema-1 face it saw before
        for path in sorted((FIX/'invalid').glob('*.json')): # schema-1 refusals keep their schema-1 pointers through normalize
            v=json.loads(path.read_text());bad=patched(doc(DEFAULT),v['patch'])
            with self.assertRaises(F.Refused)as cm:F.normalize(bad)
            self.assertEqual({'error':cm.exception.code,'at':cm.exception.at},v['expect'],path.name)
    def test_warnings_window_overlap_and_prefixes(self):
        value=doc(THREE);value['rules']['windows'].append({'page':'hello','start':'09:30','end':'11:00','days':[5,6]})
        value['rules']['windows'].append({'page':'hello','start':'11:00','end':'12:00','days':[0,1,2,3,4,5,6]})
        self.assertEqual(F.warnings(value),[{'warning':'keep_clear_crossed','at':'pages[0].containers[2]'},{'warning':'window_overlap','at':'rules.windows[1]'}])
        overnight=doc(THREE);overnight['rules']['windows']=[{'page':'hello','start':'23:00','end':'01:00','days':[5]},{'page':'morning','start':'00:30','end':'02:00','days':[6]}]
        self.assertEqual(F.warnings(overnight)[1:],[{'warning':'window_overlap','at':'rules.windows[1]'}]) # Friday's night runs into Saturday
        self.assertEqual(F.warnings(DEFAULT),[]);self.assertEqual(F.warnings({'schema':2}),[])
    def test_rules_vectors(self):
        n=0
        for name,case,face,rules,c in rule_cases():
            n+=1;lt=c['localTime']
            with self.subTest(file=name,case=case):
                self.assertEqual(F.local_time(lt['epochS'],lt['tz']),{'day':lt['day'],'minute':lt['minute']})
                self.assertEqual(F.active_page(face,lt,c['presence'],c['latch'],rules),c['expect'])
        self.assertEqual(n,88)
    def test_local_time_unknown_zone_is_utc(self):
        self.assertEqual(F.local_time(EPOCH['mon-0930'],'Nowhere/Atlantis'),F.local_time(EPOCH['mon-0930'],'UTC'))
        self.assertEqual(F.local_time(EPOCH['mon-0930'],NY),{'day':1,'minute':570})
    def test_projections(self):
        self.assertEqual(F.project(THREE,'morning'),{'schema':1,'canvas':THREE['canvas'],'theme':THREE['theme'],'containers':THREE['pages'][1]['containers']})
        asleep=F.project(THREE,'home',asleep=True)
        self.assertEqual([c['id']for c in asleep['containers']],['main','toasts']);self.assertIsNone(F.validate(asleep)and None)
        for page in ('home','morning','hello'):
            self.assertEqual(F.validate(F.project(THREE,page)),F.project(THREE,page));self.assertEqual(F.validate(F.project(THREE,page,True)),F.project(THREE,page,True))
            one=F.single_page(THREE,page);self.assertEqual(F.validate(one),one);self.assertEqual(one['rules'],F.DEFAULT_RULES)
            self.assertEqual(one['pages'],[{'id':'home','name':next(p['name']for p in THREE['pages']if p['id']==page),'containers':next(p['containers']for p in THREE['pages']if p['id']==page)}])
        self.assertTrue(F.rich(THREE));self.assertFalse(F.rich(DEFAULT2))
        renamed=doc(DEFAULT2);renamed['pages'][0]['name']='Main';self.assertTrue(F.rich(renamed))
        timed=doc(DEFAULT2);timed['rules']['sleep']['start']='23:00';self.assertTrue(F.rich(timed))

class Store(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=1000.;self.epoch=EPOCH['mon-0930']-77400;self.zone=NY;self.core=self.open() # Sunday noon: writes raise the clock floor, so tests only move forward from here
    def open(self):
        core=C.DisplayCore(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:float(self.epoch),zone=lambda:self.zone)
        core.face_preview_seq=0;core.face_projection_seq=0;return core
    def tearDown(self):self.core.close();self.tmp.cleanup()
    @property
    def owner(self):return self.core.owner_principal
    @property
    def kiosk(self):return self.core.kiosk_principal
    def raw(self):return self.core.tokens.db.execute('SELECT revision,value FROM face WHERE id=1').fetchone()
    def refused(self,call):
        with self.assertRaises(C.Refused)as cm:call()
        return cm.exception.status,cm.exception.code,cm.exception.at
    def test_schema1_row_is_normalized_on_read_without_update(self):
        with self.core.tokens.db:
            self.core.tokens.db.execute('UPDATE face SET revision=7,value=? WHERE id=1',(F.canonical(CYCLE),))
            self.core.tokens.db.execute('INSERT INTO face_history VALUES(7,1.0,?)',(F.canonical(CYCLE),))
        before=self.raw()
        self.assertEqual(self.core.owner_face(self.owner)['face'],F.normalize(CYCLE))
        self.assertEqual(self.core.face_document(self.kiosk,schema=2),('r7',F.normalize(CYCLE),None))
        self.assertEqual(self.core.face_document(self.kiosk)[1],CYCLE)
        self.assertEqual(self.raw(),before);self.assertEqual(json.loads(self.raw()[1])['schema'],1) # no UPDATE on GET
        self.assertEqual(self.core.face_history(self.owner),[{'revision':7,'ts':1.0}])
        self.assertEqual(self.core.save_face(self.owner,F.normalize(CYCLE),7),{'revision':8}) # the next explicit save writes schema 2
        self.assertEqual(json.loads(self.raw()[1]),F.normalize(CYCLE))
    def test_schema1_save_writes_schema2(self):
        self.assertEqual(self.core.save_face(self.owner,CYCLE,0),{'revision':1})
        self.assertEqual(self.core.read_face(self.owner),(1,F.normalize(CYCLE)));self.assertEqual(json.loads(self.raw()[1])['schema'],2)
    def test_schema1_save_over_rich_document_is_refused_without_loss(self):
        self.core.save_face(self.owner,THREE,0)
        self.assertEqual(self.refused(lambda:self.core.save_face(self.owner,DEFAULT,1)),(409,'face_upgrade_required',None))
        self.assertEqual(self.core.read_face(self.owner),(1,THREE))
        # An old client with a stale revision is refused too, still without loss; a new client saves.
        self.assertEqual(self.refused(lambda:self.core.save_face(self.owner,DEFAULT,0))[:2],(409,'face_upgrade_required'))
        self.assertEqual(self.refused(lambda:self.core.save_face(self.owner,F.normalize(DEFAULT),0))[:2],(409,'face_revision_changed'))
        self.assertEqual(self.core.save_face(self.owner,F.normalize(DEFAULT),1),{'revision':2})
        # Over a plain single-page document an old client may still save; it lands as schema 2.
        self.assertEqual(self.core.save_face(self.owner,CYCLE,2),{'revision':3});self.assertEqual(self.core.read_face(self.owner),(3,F.normalize(CYCLE)))
        renamed=F.normalize(CYCLE);renamed['pages'][0]['name']='Main';self.core.save_face(self.owner,renamed,3)
        self.assertEqual(self.refused(lambda:self.core.save_face(self.owner,CYCLE,4))[:2],(409,'face_upgrade_required'))
        # Reset is explicit; a schema-1 save over the default (NULL) row is fine.
        self.core.reset_face(self.owner,4);self.assertEqual(self.core.save_face(self.owner,DEFAULT,5),{'revision':6})
        rows=self.core.tokens.db.execute('SELECT event,subject FROM audit').fetchall()
        self.assertIn('refused.face_upgrade_required',[e for e,_ in rows]) # audited like every refusal, never with document content
        self.assertFalse(any('pages'in e+s or 'morning'in e+s for e,s in rows))
    def test_revert_schema1_history_creates_a_schema2_revision(self):
        self.core.save_face(self.owner,CYCLE,0)
        with self.core.tokens.db:self.core.tokens.db.execute('UPDATE face_history SET value=? WHERE revision=1',(F.canonical(CYCLE),)) # a pre-upgrade row
        self.core.save_face(self.owner,THREE,1)
        self.assertEqual(self.core.revert_face(self.owner,2,1),{'revision':3}) # the explicit exception: an older single-page layout
        self.assertEqual(self.core.read_face(self.owner),(3,F.normalize(CYCLE)));self.assertEqual(json.loads(self.raw()[1])['schema'],2)
        self.assertEqual(self.core.revert_face(self.owner,3,2),{'revision':4});self.assertEqual(self.core.read_face(self.owner)[1],THREE)
    def test_size_bound_is_the_canonical_document_and_refusal_never_mutates(self):
        self.assertEqual(self.core.save_face(self.owner,LIMITS,0),{'revision':1})
        big=doc(LIMITS);big['theme']['pad']='x'*(49153-len(F.canonical(LIMITS))-9)
        self.assertEqual(len(F.canonical(big)),49153)
        self.assertEqual(self.refused(lambda:self.core.save_face(self.owner,big,1)),(400,'face_too_large',''))
        self.assertEqual(self.refused(lambda:self.core.preview_face(self.owner,big)),(400,'face_too_large',''))
        self.assertEqual(self.core.read_face(self.owner),(1,LIMITS));self.assertEqual(len(self.core.face_history(self.owner)),1);self.assertIsNone(self.core.face_preview)
    def test_api4_tags_change_only_on_writes(self):
        self.core.save_face(self.owner,THREE,0)
        seen=set()
        for epoch in (EPOCH['mon-0930'],EPOCH['tue-2300'],EPOCH['wed-0630']):
            self.epoch=epoch;self.assertEqual(self.core.face_document(self.kiosk,schema=2),('r1',THREE,None));seen.add(self.core.face_tag(schema=2))
        self.assertEqual(seen,{'r1'})
    def test_api3_projection_follows_the_schedule_without_writes(self):
        self.core.save_face(self.owner,THREE,0);rows=[]
        for when in ('mon-0930','tue-2300','wed-0630','wed-1200','wed-1200','mon-0930'):
            self.epoch=EPOCH[when];tag,face,left=self.core.face_document(self.kiosk);rows.append((tag,[c['id']for c in face['containers']]))
            self.assertIsNone(left);self.assertEqual(self.core.face_tag(),tag);self.assertRegex(tag,r'^r[0-9]{1,12}$');self.assertEqual(F.validate(face),face)
        home=[c['id']for c in DEFAULT['containers']]
        self.assertEqual(rows,[('r1',['main','clock','weather','today','toasts']), # Monday 09:30: the morning window
                               ('r2',['main','toasts']),                            # Tuesday 23:00: asleep, slots only
                               ('r3',home),('r3',home),('r3',home),                 # awake on Home: same tag, same document
                               ('r4',['main','clock','weather','today','toasts'])]) # back to morning: a new tag, never an old one
        self.assertEqual(self.core.face_tag(schema=2),'r1') # the stored revision did not move
    def test_api3_projection_at_a_fake_clock_boundary(self):
        self.core.save_face(self.owner,THREE,0);self.epoch=EPOCH['mon-0930']-31*60+59 # Monday 08:59:59
        before=self.core.face_tag();self.assertEqual(self.core.face_document(self.kiosk)[1],F.project(THREE,'home'))
        self.epoch+=1;after=self.core.face_tag();self.assertNotEqual(before,after) # 09:00:00, no write
        self.assertEqual(self.core.face_document(self.kiosk),(after,F.project(THREE,'morning'),None))
        self.epoch+=59;self.assertEqual(self.core.face_tag(),after)
    def test_api3_projection_clock_invalid_and_zone_change(self):
        self.core.save_face(self.owner,THREE,0);self.epoch=EPOCH['tue-2300']
        self.assertEqual([c['id']for c in self.core.face_document(self.kiosk)[1]['containers']],['main','toasts'])
        self.zone='Asia/Tokyo';self.assertEqual(self.core.face_document(self.kiosk)[1],F.project(THREE,'home')) # Wednesday 13:00 in Tokyo
        self.zone=NY;self.core.utc_high=self.epoch+3600;self.assertFalse(self.core.clock_ready())   # the clock stepped back: not credible
        self.assertEqual(self.core.face_document(self.kiosk)[1],F.project(THREE,'home'))
    def test_projection_tags_restart_on_a_new_generation(self):
        self.core.save_face(self.owner,THREE,0);tags=set();bases=set()
        for _ in range(6):
            self.core.close();self.core=C.DisplayCore(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:float(self.epoch),zone=lambda:self.zone)
            bases.add(self.core.face_projection_seq);self.assertTrue(0<=self.core.face_projection_seq<2**31)
            tag=self.core.face_tag();self.assertRegex(tag,r'^r[0-9]{1,12}$');tags.add(tag)
        self.assertGreater(len(bases),1);self.assertGreater(len(tags),1)
        self.core.face_projection_seq=2**31-1;self.epoch=EPOCH['tue-2300'];self.assertRegex(self.core.face_tag(),r'^r[0-9]{1,12}$')
    def test_preview_page_projection_expiry_and_cancel(self):
        self.core.save_face(self.owner,THREE,0);self.epoch=EPOCH['mon-0930']
        self.assertEqual(self.core.preview_face(self.owner,THREE,'hello'),{'expiresInS':120})
        self.assertEqual(self.core.face_document(self.kiosk,schema=2),('p1',F.single_page(THREE,'hello'),120000))
        self.assertEqual(self.core.face_document(self.kiosk),('p1',F.project(THREE,'hello'),120000)) # rules disabled: no window, no sleep
        self.epoch=EPOCH['tue-2300'];self.now+=60
        self.assertEqual(self.core.face_document(self.kiosk),('p1',F.project(THREE,'hello'),60000)) # schedule moves never renew or change it
        self.now+=60;tag,face,left=self.core.face_document(self.kiosk) # expired: the stored face at its CURRENT scheduled page
        self.assertEqual((face,left),(F.project(THREE,'home',asleep=True),None));self.assertRegex(tag,r'^r')
        self.assertEqual(self.core.face_document(self.kiosk,schema=2),('r1',THREE,None))
        self.assertEqual(self.refused(lambda:self.core.preview_face(self.owner,THREE,'gone')),(400,'face_page_invalid','page'))
        self.assertEqual(self.refused(lambda:self.core.preview_face(self.owner,THREE,7)),(400,'face_page_invalid','page'))
        self.assertEqual(self.core.preview_face(self.owner,CYCLE),{'expiresInS':120}) # schema 1, page defaults to Home
        self.assertEqual(self.core.face_document(self.kiosk),('p2',CYCLE,120000)) # refused previews never used a tag;self.assertEqual(self.core.face_document(self.kiosk,schema=2)[1],F.single_page(F.normalize(CYCLE),'home'))
        self.assertEqual(self.core.face_history(self.owner)[0]['revision'],1) # never in history
        self.core.save_face(self.owner,THREE,1);self.assertEqual(self.core.face_tag(schema=2),'r2') # save cancels
        self.core.preview_face(self.owner,THREE,'morning');self.core.revert_face(self.owner,2,1);self.assertEqual(self.core.face_tag(schema=2),'r3')
        self.core.preview_face(self.owner,THREE,'morning');self.core.reset_face(self.owner,3);self.assertEqual(self.core.face_tag(schema=2),'r4')
    def test_preview_of_a_schema1_draft_is_allowed_over_a_rich_face(self):
        self.core.save_face(self.owner,THREE,0);self.assertEqual(self.core.preview_face(self.owner,DEFAULT),{'expiresInS':120})
        self.assertEqual(self.core.read_face(self.owner),(1,THREE))
    def test_owner_view_mirror_time_and_schedule_prediction(self):
        self.core.save_face(self.owner,THREE,0);self.epoch=EPOCH['mon-0930']
        view=self.core.owner_face(self.owner)
        self.assertEqual(view['mirrorTime'],{'epochS':EPOCH['mon-0930'],'tz':NY,'clockValid':True})
        self.assertEqual(view['nowShowing'],{'source':'schedule-prediction','page':'morning','asleep':False,'why':'window','nextBoundary':30,'motion':'not-applied'})
        self.assertEqual(view['warnings'],[{'warning':'keep_clear_crossed','at':'pages[0].containers[2]'}])
        self.assertEqual((view['face'],view['default'],view['revision'],view['isDefault']),(THREE,DEFAULT2,1,False))
        self.core.utc_high=self.epoch+3600;view=self.core.owner_face(self.owner)
        self.assertEqual(view['mirrorTime']['clockValid'],False);self.assertEqual(view['nowShowing']['why'],'clock')
        self.zone='Not/AZone';self.core.utc_high=0;self.assertEqual(self.core.owner_face(self.owner)['mirrorTime']['tz'],'UTC')
    def test_system_zone_reads_localtime(self):
        with tempfile.TemporaryDirectory()as d:
            link=Path(d)/'localtime';link.symlink_to('/usr/share/zoneinfo/America/New_York')
            self.assertEqual(C.system_zone(link,Path(d)/'timezone'),'America/New_York')
            (Path(d)/'timezone').write_text('Europe/London\n');link.unlink();self.assertEqual(C.system_zone(link,Path(d)/'timezone'),'Europe/London')
            (Path(d)/'timezone').write_text('../../etc/passwd\n');self.assertEqual(C.system_zone(link,Path(d)/'timezone'),'UTC')
            os.unlink(Path(d)/'timezone');self.assertEqual(C.system_zone(link,Path(d)/'timezone'),'UTC')
    def test_face_body_parser_is_route_specific(self):
        self.assertEqual(C.FACE_BODY_LIMIT,49152+4096)
        with self.assertRaises(C.Refused)as cm:C.parse(b'{"a":"'+b'x'*16380+b'"}')
        self.assertEqual(cm.exception.code,'invalid_json_size') # the generic agent/auth limit is unchanged
        body=json.dumps({'revision':0,'face':LIMITS}).encode();self.assertGreater(len(body),16384);self.assertEqual(C.face_body(body)['face'],LIMITS)
        with self.assertRaises(C.Refused)as cm:C.face_body(b'{"face":"'+b'x'*(C.FACE_BODY_LIMIT)+b'"}')
        self.assertEqual((cm.exception.status,cm.exception.code),(413,'face_too_large'))
        for raw,code in ((b'{"face":{},"face":{}}','duplicate_field'),(b'{"face":NaN}','nonfinite_json'),(b'[]','object_required')):
            with self.assertRaises(C.Refused)as cm:C.face_body(raw)
            self.assertEqual(cm.exception.code,code)

@unittest.skipIf(aiohttp is None,'aiohttp required for the HTTP adapter')
class Routes(unittest.IsolatedAsyncioTestCase):
    ORIGIN='https://mirror.test:8443'
    class Auth:
        async def check(self,password=None):return 'synthetic' if password in (None,'synthetic-password')else None
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=1000.;self.epoch=EPOCH['mon-0930'];self.sock=str(Path(self.tmp.name)/'kiosk.sock')
        (Path(self.tmp.name)/'state').mkdir(mode=0o700)
        self.service=R.Control(Path(self.tmp.name)/'state',clock=lambda:self.now,utc=lambda:float(self.epoch),zone=lambda:NY,auth=self.Auth())
        self.service.face_preview_seq=0;self.service.face_projection_seq=0
        self.client=TestClient(TestServer(R.create_app(self.service,origin=self.ORIGIN,networks=['127.0.0.0/8'])));await self.client.start_server()
        self.host={'Host':'mirror.test:8443','Origin':self.ORIGIN}
        self.runner=web.AppRunner(R.create_kiosk_app(self.service,uid=os.getuid()));await self.runner.setup();await web.UnixSite(self.runner,self.sock).start()
    async def asyncTearDown(self):await self.runner.cleanup();await self.client.close();self.service.close();self.tmp.cleanup()
    async def call(self,method,path,data=None,headers=None,raw=None):
        if raw is not None:resp=await self.client.request(method,path,data=raw,headers=dict(headers,**{'Content-Type':'application/json'}))
        else:resp=await self.client.request(method,path,json=data,headers=headers or {'Host':'mirror.test:8443'})
        return resp,await resp.json()
    async def login(self):
        resp,body=await self.call('POST','/owner/login',{'password':'synthetic-password'},self.host)
        return {**self.host,'Cookie':resp.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':body['csrf']}
    async def unix(self,path):
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=self.sock))as s:
            async with s.get('http://localhost'+path)as r:return r.status,await r.json(),len(await r.read())
    async def test_owner_save_preview_and_read_schema2_over_16k(self):
        owner=await self.login();body=json.dumps({'revision':0,'face':LIMITS}).encode();self.assertGreater(len(body),16384)
        resp,reply=await self.call('PUT','/owner/face',None,owner,raw=body);self.assertEqual(resp.status,200,reply);self.assertEqual(reply['revision'],1)
        self.assertTrue(all(w['at'].startswith('pages[')for w in reply['warnings']))
        resp,reply=await self.call('POST','/owner/face/preview',None,owner,raw=json.dumps({'face':LIMITS,'page':'page-3'}).encode())
        self.assertEqual((resp.status,reply['expiresInS']),(200,120))
        resp,view=await self.call('GET','/owner/face',headers=owner)
        self.assertEqual(set(view),{'revision','isDefault','face','default','catalog','history','preview','warnings','mirrorTime','nowShowing'})
        self.assertEqual((view['face'],view['default'],view['preview']['active']),(LIMITS,DEFAULT2,True))
        self.assertEqual(view['nowShowing']['source'],'schedule-prediction')
    async def test_owner_refusals_and_upgrade_required(self):
        owner=await self.login();await self.call('PUT','/owner/face',{'revision':0,'face':THREE},owner)
        resp,body=await self.call('PUT','/owner/face',{'revision':1,'face':DEFAULT},owner);self.assertEqual((resp.status,body),(409,{'error':'face_upgrade_required'}))
        resp,body=await self.call('PUT','/owner/face',{'revision':1,'face':patched(doc(THREE),[{'op':'remove','path':'/pages/1'}])},owner)
        self.assertEqual((resp.status,body),(400,{'error':'face_rule_invalid','at':'rules.windows[0].page'}))
        for bad in ({'face':THREE,'page':'gone'},{'face':THREE,'page':None},{'face':THREE,'page':'hello','x':1}):
            resp,body=await self.call('POST','/owner/face/preview',bad,owner)
            self.assertEqual(resp.status,400,bad);self.assertIn(body['error'],('face_page_invalid','face_fields'))
        compact=lambda v:json.dumps(v,separators=(',',':')).encode()
        big=doc(LIMITS);big['theme']['pad']='x'*42000;raw=compact({'revision':1,'face':big});self.assertTrue(C.FACE_BODY_LIMIT<len(raw)<65536)
        resp,body=await self.call('PUT','/owner/face',None,owner,raw=raw);self.assertEqual((resp.status,body),(413,{'error':'face_too_large'})) # the route bound, before parsing
        over=doc(LIMITS);over['theme']['pad']='x'*(49153-len(F.canonical(LIMITS))-9);raw=compact({'revision':1,'face':over});self.assertLess(len(raw),C.FACE_BODY_LIMIT)
        resp,body=await self.call('PUT','/owner/face',None,owner,raw=raw);self.assertEqual((resp.status,body),(400,{'error':'face_too_large','at':''})) # the document bound
        resp,body=await self.call('POST','/owner/face/preview',None,owner,raw=compact({'face':over,'page':'home'}));self.assertEqual((resp.status,body),(400,{'error':'face_too_large','at':''}))
        self.assertEqual(self.service.read_face(self.service.owner_principal),(1,THREE))
    async def test_unix_negotiation_and_refusals(self):
        self.service.save_face(self.service.owner_principal,THREE,0)
        status,body,_=await self.unix('/display');self.assertEqual((status,body['face_tag']),(200,'r1'))
        # Card receipts in /ack are advertised, so a newer renderer never sends them to an older control.
        self.assertEqual(body['ack'],{'card':True,'epoch':True,'stage':True})
        self.assertRegex(body['display']['paint_epoch'],r'^[0-9a-f]{32}$')
        status,body,_=await self.unix('/display?schema=2');self.assertEqual((status,body['face_tag']),(200,'r1'))
        self.epoch=EPOCH['tue-2300']
        status,body,_=await self.unix('/display');self.assertEqual(body['face_tag'],'r2')
        status,body,_=await self.unix('/display?layout=regions-v2&schema=2');self.assertEqual(body['face_tag'],'r1')
        self.assertEqual((await self.unix('/face'))[:2],(200,{'tag':'r2','face':F.project(THREE,'home',True),'expires_in_ms':None}))
        self.assertEqual((await self.unix('/face?schema=2'))[:2],(200,{'tag':'r1','face':THREE,'expires_in_ms':None}))
        for path in ('/face?schema=1','/face?schema=3','/face?schema=2&schema=2','/face?x=1','/display?schema=1','/display?schema=2&schema=2','/display?layout=regions-v2&layout=regions-v2','/display?x=1'):
            status,body,_=await self.unix(path);self.assertEqual((status,body),(400,{'error':'schema_invalid'}),path)
    async def test_end_to_end_over_16k_through_unix_and_lumenos_web(self):
        owner=await self.login();resp,_=await self.call('PUT','/owner/face',None,owner,raw=json.dumps({'revision':0,'face':LIMITS}).encode());self.assertEqual(resp.status,200)
        status,body,size=await self.unix('/face?schema=2');self.assertEqual((status,body['face']),(200,LIMITS));self.assertGreater(size,16384);self.assertLessEqual(size,WEB.FACE_LIMIT)
        loop=asyncio.get_running_loop()
        def control(method,path,payload=None):
            with mock.patch.object(WEB.pwd,'getpwnam',return_value=mock.Mock(pw_uid=os.getuid())):return WEB.control_request(method,path,payload,socket_path=self.sock)
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        server=ThreadingHTTPServer(('127.0.0.1',0),WEB.handler(Path(folder.name),b'{"version":"1.0.0","files":[]}',b'{}',control=control))
        thread=Thread(target=server.serve_forever,daemon=True);thread.start();self.addCleanup(lambda:(server.shutdown(),server.server_close(),thread.join(2)))
        def fetch(path):
            try:
                with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:%d%s'%(server.server_port,path),headers={'Host':'127.0.0.1:8080'}))as r:raw=r.read();return r.status,json.loads(raw),len(raw)
            except urllib.error.HTTPError as e:return e.code,None,0
        status,body,size=await loop.run_in_executor(None,fetch,'/api/face?schema=2')
        self.assertEqual((status,body),(200,{'tag':'r1','face':LIMITS,'expires_in_ms':None}));self.assertGreater(size,16384)
        status,body,_=await loop.run_in_executor(None,fetch,'/api/face');self.assertEqual(status,200);self.assertEqual(body['face']['schema'],1)
        status,body,_=await loop.run_in_executor(None,fetch,'/api/display?schema=2');self.assertEqual((status,body['face_tag']),(200,'r1'))
        status,_,_=await loop.run_in_executor(None,fetch,'/api/face?schema=1');self.assertEqual(status,400)

class LumenosWebNegotiation(unittest.TestCase):
    def serve(self,control):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        server=ThreadingHTTPServer(('127.0.0.1',0),WEB.handler(Path(folder.name),b'{"version":"1.0.0","files":[]}',b'{}',control=control))
        thread=Thread(target=server.serve_forever,daemon=True);thread.start();self.addCleanup(lambda:(server.shutdown(),server.server_close(),thread.join(2)))
        return 'http://127.0.0.1:%d'%server.server_port
    def fetch(self,url,headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=headers or {'Host':'127.0.0.1:8080'}))as r:return r.status,json.loads(r.read())
        except urllib.error.HTTPError as e:return e.code,None
    def test_fixed_allowlist_forwards_only_schema2(self):
        calls=[];replies={'/face':{'tag':'r9','face':DEFAULT,'expires_in_ms':None},'/face?schema=2':{'tag':'r1','face':THREE,'expires_in_ms':None}}
        def control(method,path,payload=None):
            calls.append(path);return replies.get(path,{'display':{'schema':1,'generation':'g','seq':1,'entries':[]},'face_tag':'r1'})
        url=self.serve(control)
        self.assertEqual(self.fetch(url+'/api/face'),(200,replies['/face']));self.assertEqual(self.fetch(url+'/api/face?schema=2'),(200,replies['/face?schema=2']))
        self.assertEqual(self.fetch(url+'/api/display')[0],200);self.assertEqual(self.fetch(url+'/api/display?schema=2')[0],200)
        self.assertEqual(self.fetch(url+'/api/display?schema=2',{'Host':'127.0.0.1:8080','X-LumenOS-Layout':'regions-v2'})[0],200)
        self.assertEqual(calls,['/face','/face?schema=2','/display','/display?schema=2','/display?layout=regions-v2&schema=2'])
        for query in ('schema=1','schema=3','schema=2&schema=2','schema=2&x=1','x=1','schema=','schema=02','SCHEMA=2','schema=2%00','layout=regions-v2'):
            for path in ('/api/face','/api/display'):self.assertEqual(self.fetch(url+path+'?'+query)[0],400,path+'?'+query)
        self.assertEqual(self.fetch(url+'/api/face?schema=2',{'Host':'evil.test'})[0],403)
        self.assertEqual(len(calls),5) # nothing refused reached the control core
        for path in ('/face?schema=2','/display?schema=2','/display?layout=regions-v2&schema=2'):
            with self.assertRaises(OSError):WEB.control_request('GET',path,socket_path='/nonexistent/kiosk.sock') # allowlisted
        for path in ('/face?schema=1','/face?schema=2&schema=2','/display?schema=2&layout=regions-v2'):
            with self.assertRaisesRegex(ValueError,'control operation refused'):WEB.control_request('GET',path,socket_path='/nonexistent')
    def test_max_document_envelope_fits_the_proxy(self):
        pad={'pad':''};pad['pad']='x'*(49152-len(F.canonical(pad)));self.assertEqual(len(F.canonical(pad)),49152)
        reply={'tag':'p'+'9'*12,'face':pad,'expires_in_ms':120000}
        url=self.serve(lambda method,path,payload=None:reply);status,body=self.fetch(url+'/api/face?schema=2')
        self.assertEqual((status,body),(200,reply))
        wire=json.dumps(reply,separators=(',',':')).encode();self.assertLess(len(wire),WEB.FACE_LIMIT)

class Packaging(unittest.TestCase):
    def test_openapi_documents_schema2(self):
        O=load('pages_openapi',BASE/'openapi_spec.py');api=O.build(BASE/'display-v1.json');schemas=api['components']['schemas']
        self.assertEqual(schemas['FacePages'],fixture('face-pages.schema.json'));self.assertEqual(schemas['Face'],fixture('face.schema.json'))
        self.assertEqual(schemas['FaceChange']['properties']['face'],{'oneOf':[{'$ref':'#/components/schemas/Face'},{'$ref':'#/components/schemas/FacePages'}]})
        self.assertIn('page',schemas['FacePreview']['properties']);self.assertEqual(schemas['FacePreview']['required'],['face'])
        self.assertEqual(schemas['FaceOwner']['properties']['face'],{'$ref':'#/components/schemas/FacePages'})
        self.assertTrue({'mirrorTime','nowShowing'}<=set(schemas['FaceOwner']['required']))
        codes=set(schemas['Error']['x-face-error-codes'])
        self.assertTrue({'face_page_invalid','face_page_duplicate','face_home_required','face_rule_invalid','face_page_slot_missing','face_upgrade_required'}<=codes)
        self.assertIn('window_overlap',schemas['FaceWarning']['properties']['warning']['enum'])
        self.assertIn('schema=2',api['x-local-unix-routes']['/face']['get']['description']);self.assertIn('schema=2',api['x-local-unix-routes']['/display']['get']['description'])

if __name__=='__main__':unittest.main()
