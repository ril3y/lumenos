"""Owner face layout (spec sections 3, 4 and 15): validator vectors, storage, owner routes,
kiosk delivery, lumenos-web proxy, OpenAPI and packaging. Synthetic data, loopback/Unix only."""
import asyncio
import copy
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import socket
import socketserver
import sqlite3
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'services/lumenos-control/server';FIX=ROOT/'tests/fixtures/face'
def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(path));spec=importlib.util.spec_from_loader(name,loader)
    module=importlib.util.module_from_spec(spec);loader.exec_module(module);return module
F=load('face_under_test',BASE/'face.py')
C=load('face_contract',ROOT/'services/lumenos-control/contract.py')
WEB=load('face_web',ROOT/'services/lumenos-kiosk/lumenos-web')
try:
    import aiohttp
    from aiohttp import web
    from aiohttp.test_utils import TestClient,TestServer
    sys.path.insert(0,str(BASE));R=load('face_runtime',BASE/'runtime.py')
except ImportError:
    # CI (scripts/build-system.sh --mode checks) sets LUMENOS_REQUIRE_TRANSPORT=1: the HTTP/Unix
    # transport tests below must run there, so a missing aiohttp fails loudly instead of skipping.
    if os.environ.get('LUMENOS_REQUIRE_TRANSPORT')=='1':raise
    aiohttp=None

def fixture(name):return json.loads((FIX/name).read_text())
DEFAULT=fixture('valid/default.json');DEFAULT2=fixture('pages/migrated/default.json') # stored and owner documents are schema 2
def two(value):return F.normalize(value)
def default():return copy.deepcopy(DEFAULT)
def patched(doc,ops):
    """RFC 6902 add/remove/replace, the only ops the vectors use."""
    for op in ops:
        parts=[p.replace('~1','/').replace('~0','~')for p in op['path'].split('/')[1:]];parent=doc
        for p in parts[:-1]:parent=parent[int(p)]if isinstance(parent,list)else parent[p]
        key=parts[-1]
        if isinstance(parent,list):
            if op['op']=='add':parent.insert(len(parent)if key=='-'else int(key),copy.deepcopy(op['value']))
            elif op['op']=='remove':del parent[int(key)]
            else:parent[int(key)]=copy.deepcopy(op['value'])
        elif op['op']=='remove':del parent[key]
        else:parent[key]=copy.deepcopy(op['value'])
    return doc
def vectors():
    for path in sorted((FIX/'invalid').glob('*.json')):
        v=json.loads(path.read_text());assert v['base']=='default';yield path.name,patched(default(),v['patch']),v['expect']
def outcome(value):
    try:F.validate(value)
    except F.Refused as e:return {'error':e.code,'at':e.at}
def guide(**kw):
    return {'id':'kc-test','x':900,'y':1804,'w':120,'h':56,'z':0,'mode':'stack','align':'start','cycle':None,
            'visibility':{'when':'always','holdS':30,'fadeInMs':0,'fadeOutMs':0,'onUnknown':'show'},'apps':[{'app':'keep-clear','opts':{}}],**kw}

class Validator(unittest.TestCase):
    def test_every_invalid_vector_gives_exactly_expect(self):
        names=[]
        for name,doc,expect in vectors():
            names.append(name)
            with self.subTest(name):self.assertEqual(outcome(doc),expect)
        self.assertEqual(len(names),31);self.assertIn('containers-overlap.json',names);self.assertIn('guide-shared.json',names)
        self.assertIn('missing-slot-and-bad-slot.json',names) # slot shape is checked before required-slot presence
        for n in ('order-document.json','order-missing-after-extra.json','order-option-extra.json'):self.assertIn(n,names)
    def test_fixture_manifest_is_exact(self):
        """Fixture edits must be deliberate: MANIFEST.sha256 lists every file with its hash. The UI repo
        keeps a byte-identical copy (manifest included); set LUMENOS_UI_REPO to compare against it."""
        import hashlib
        lines=(FIX/'MANIFEST.sha256').read_text().splitlines();listed={}
        for line in lines:
            digest,name=line.split('  ',1);self.assertRegex(digest,'^[0-9a-f]{64}$');self.assertNotIn(name,listed);listed[name]=digest
        present=sorted(str(p.relative_to(FIX))for p in FIX.rglob('*')if p.is_file()and p.name!='MANIFEST.sha256'and '__pycache__'not in p.parts)
        self.assertEqual(sorted(listed),present,'fixture added/removed without regenerating MANIFEST.sha256')
        for name,digest in listed.items():self.assertEqual(hashlib.sha256((FIX/name).read_bytes()).hexdigest(),digest,name)
        ui=os.environ.get('LUMENOS_UI_REPO')
        if ui:
            other=Path(ui)/'tests/fixtures/face'
            self.assertEqual((other/'MANIFEST.sha256').read_bytes(),(FIX/'MANIFEST.sha256').read_bytes(),'UI fixture manifest differs')
            for name in listed:self.assertEqual((other/name).read_bytes(),(FIX/name).read_bytes(),name)
    def test_valid_fixtures_and_keep_clear_warnings(self):
        for name in ('default','cycle-motion'):
            doc=fixture('valid/%s.json'%name);self.assertEqual(F.validate(doc),doc)
        self.assertEqual(F.warnings(DEFAULT),[{'warning':'keep_clear_crossed','at':'containers[2]'}])
        self.assertEqual(F.warnings(fixture('valid/cycle-motion.json')),[])
        doc=default();doc['containers'][6].update(x=540,w=170);self.assertIsNone(outcome(doc));self.assertEqual(F.warnings(doc),[]) # guide between now and weather
        self.assertEqual(F.warnings({'schema':2}),[])
        doc=default();doc['containers'].append(guide(id='kc-main',x=100,y=500,w=200,h=200)) # slots crossing a guide warn; guides overlap anything
        self.assertEqual(F.warnings(doc),[{'warning':'keep_clear_crossed','at':'containers[0]'},{'warning':'keep_clear_crossed','at':'containers[2]'}])
    def test_pinned_literals_equal_the_fixture_bytes(self):
        self.assertEqual(F.DEFAULT_FACE,DEFAULT);self.assertEqual(F.CATALOG,fixture('catalog.json'))
        self.assertEqual(F.SCHEMA,fixture('face.schema.json'));self.assertEqual(F.PRESETS,fixture('catalog.json')['presets'])
        self.assertEqual(set(F.CATALOG['apps']),{k[2:]for k in F.SCHEMA['$defs']if k.startswith('a-')})
        self.assertIsNot(F.resolve(None),F.DEFAULT_PAGES);self.assertEqual(F.resolve(None),DEFAULT2);self.assertEqual(F.project(F.resolve(None),'home'),DEFAULT)
    def test_bounds_plus_minus_one(self):
        cases=[('x',60,59),('x',900,901),('y',60,59),('y',1804,1805),('w',120,119),('h',56,55),('z',0,-1),('z',20,21)]
        for key,ok,bad in cases:
            with self.subTest(key=key,ok=ok):
                kw=dict(x=60 if key=='x'and ok==60 else 900,y=60 if key=='y'and ok==60 else 1804);kw[key]=ok
                doc=default();doc['containers'].append(guide(**kw));self.assertIsNone(outcome(doc))
                doc['containers'][7][key]=bad;self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[7].'+key})
        doc=default();doc['containers'].append(guide(x=60,y=60,w=960,h=1800));self.assertIsNone(outcome(doc))
        for key in ('w','h'):
            bad=default();bad['containers'].append(guide(x=60,y=60,w=960,h=1800));bad['containers'][7][key]+=1
            self.assertEqual(outcome(bad),{'error':'face_fields','at':'containers[7].'+key})
        def footer_cycle(dwell,fade):
            doc=default();c=doc['containers'][4];c['mode']='cycle';c['cycle']={'dwellS':dwell,'crossfadeMs':fade};return doc
        for dwell,fade,expect in [(3,0,None),(600,2000,None),(2,0,'dwellS'),(601,0,'dwellS'),(3,-100,'crossfadeMs'),(3,2100,'crossfadeMs'),(3,150,'crossfadeMs')]:
            self.assertEqual(outcome(footer_cycle(dwell,fade)),None if expect is None else {'error':'face_fields','at':'containers[4].cycle.'+expect})
        for key,good,bads in [('holdS',(5,3600),(4,3601)),('fadeInMs',(0,10000),(-100,10100,50)),('fadeOutMs',(0,10000),(-100,10100,1550))]:
            for v in good:
                doc=default();doc['containers'][3]['visibility'][key]=v;self.assertIsNone(outcome(doc))
            for v in bads:
                doc=default();doc['containers'][3]['visibility'][key]=v
                self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[3].visibility.'+key})
        for alpha,expect in [(1,None),(8,None),(0,'face_fields'),(9,'face_fields')]:
            doc=default();doc['theme']['tint']={'color':'#000000','alphaPct':alpha}
            self.assertEqual(outcome(doc),None if expect is None else {'error':expect,'at':'theme.tint.alphaPct'})
    def test_bool_and_float_are_never_ints(self):
        for bad in (True,False,2.0,1e2):
            doc=default();doc['containers'][2]['z']=bad;self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[2].z'})
        raw=json.dumps(DEFAULT).replace('"clockWeight": 250','"clockWeight": 250.0').encode()
        self.assertEqual(outcome(C.display_parse(raw)),{'error':'face_fields','at':'theme.clockWeight'})
        doc=default();doc['schema']=True;self.assertEqual(outcome(doc),{'error':'face_fields','at':'schema'})
        doc=default();doc['containers'][3]['apps'][0]['opts']['showRange']=1
        self.assertEqual(outcome(doc),{'error':'face_option_invalid','at':'containers[3].apps[0].opts.showRange'})
    def test_shapes_and_pointers(self):
        self.assertEqual(outcome([]),{'error':'face_fields','at':''})
        self.assertEqual(outcome({'schema':1}),{'error':'face_fields','at':'canvas'})
        doc=default();del doc['containers'][2]['z'];self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[2].z'})
        doc=default();doc['containers'][2]['apps']=[];self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[2].apps'})
        doc=default();doc['containers'][2]['apps'][0]['extra']=1;self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[2].apps[0].extra'})
        doc=default();doc['containers'][1]['apps'][0]['opts']={};self.assertEqual(outcome(doc),{'error':'face_option_invalid','at':'containers[1].apps[0].opts.show'})
        doc=default();doc['containers'][2]['apps'][1]['opts']={'x':1};self.assertEqual(outcome(doc),{'error':'face_option_invalid','at':'containers[2].apps[1].opts.x'})
        doc=default();doc['containers'][2]['id']='a'*25;self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[2].id'})
        doc=default();doc['containers'][2]['id']='now\n';self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[2].id'})
        doc=default();doc['theme']['preset']='custom';doc['theme']['colors']={'ink':'#FFFFFF','soft':'#a9a6a0','accent':'#e8c27a'}
        self.assertEqual(outcome(doc),{'error':'face_fields','at':'theme.colors.ink'})
        doc=default();doc['theme']['colors']=F.PRESETS['warm'];self.assertEqual(outcome(doc),{'error':'face_fields','at':'theme.colors'})
        doc=default();doc['containers']=doc['containers'][:1];self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers'})
        doc=default();doc['containers'][2]['apps']+=[{'app':'wordmark','opts':{'show':'never'}}]*3;self.assertEqual(outcome(doc),{'error':'face_fields','at':'containers[2].apps'})
    def test_semantic_rules_beyond_the_vectors(self):
        doc=default();doc['theme']['preset']='custom';doc['theme']['colors']={'ink':'#f4f2ee','soft':'#555555','accent':'#e8c27a'}
        self.assertEqual(outcome(doc),{'error':'face_contrast','at':'theme.colors.soft'})
        doc['theme']['colors']['soft']='#a9a6a0';self.assertIsNone(outcome(doc))
        doc=default();doc['containers'][0]['w']=599;doc['containers'][0]['x']=60;self.assertEqual(outcome(doc),{'error':'face_rect_invalid','at':'containers[0].w'})
        doc=default();doc['containers'][5]['h']=119;self.assertEqual(outcome(doc),{'error':'face_rect_invalid','at':'containers[5].h'})
        doc=default();doc['containers'][5]['mode']='cycle';self.assertEqual(outcome(doc),{'error':'face_slot_invalid','at':'containers[5].mode'})
        doc=default();doc['containers'][6]['cycle']={'dwellS':5,'crossfadeMs':0};self.assertEqual(outcome(doc),{'error':'face_slot_invalid','at':'containers[6].cycle'})
        doc=default();doc['containers'][2]['cycle']={'dwellS':5,'crossfadeMs':0};self.assertEqual(outcome(doc),{'error':'face_timing','at':'containers[2].cycle'})
        # stack: the first app not dropped at 1.5 (greeting drops, date 71); cycle: the max over all apps (greeting 105).
        doc=default();c=doc['containers'][2];c['apps']=[{'app':'greeting','opts':{}},{'app':'date','opts':{'style':'long'}}];c['h']=80;self.assertIsNone(outcome(doc))
        c['h']=70;self.assertEqual(outcome(doc),{'error':'face_too_small','at':'containers[2].h'})
        c.update(h=80,mode='cycle',cycle={'dwellS':5,'crossfadeMs':0});self.assertEqual(outcome(doc),{'error':'face_too_small','at':'containers[2].h'})
        c['h']=105;self.assertIsNone(outcome(doc))
    def test_overlap_rule_ignores_slots_and_guides(self):
        doc=default();doc['containers'][3]['x']=530;self.assertIsNone(outcome(doc)) # shared edge with now (60+470)
        doc['containers'][3]['x']=529;self.assertEqual(outcome(doc),{'error':'containers_overlap','at':'containers[3]'})
        doc=default();doc['containers'].append(guide(x=60,y=60,w=960,h=1800));doc['containers'].append(guide(id='kc-b',x=60,y=60,w=960,h=1800))
        self.assertIsNone(outcome(doc)) # any number of guides, overlapping anything
        doc=default();doc['containers'][5].update(x=60,y=60,w=960,h=480);self.assertIsNone(outcome(doc)) # toasts may layer over containers
        doc=default();doc['containers'][3]['apps'].append({'app':'keep-clear','opts':{}});self.assertEqual(outcome(doc),{'error':'face_slot_invalid','at':'containers[3].apps'})
    def test_limits(self):
        doc=default()
        for n in range(5):doc['containers'].append(guide(id='kc-%d'%n))
        self.assertIsNone(outcome(doc));doc['containers'].append(guide(id='kc-x'));self.assertEqual(outcome(doc),{'error':'face_limit','at':'containers'})
        doc=default();doc['containers'][2]['id']='x'*24;self.assertIsNone(outcome(doc))
    def test_luminance_known_values(self):
        self.assertEqual(F.luminance('#ffffff'),1.0);self.assertEqual(F.luminance('#000000'),0.0)
        self.assertAlmostEqual(F.luminance('#808080'),0.2158605,6);self.assertAlmostEqual(F.luminance('#ff0000'),0.2126,9)
        self.assertAlmostEqual(F.luminance('#555555'),0.0908417,6)
        for name,colors in F.PRESETS.items():
            self.assertGreaterEqual(F.luminance(colors['ink']),.30,name)
            for k in ('soft','accent'):self.assertGreaterEqual(F.luminance(colors[k]),.175,name+k)

class Core(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=1000.;self.core=self.open()
    def open(self):
        core=C.DisplayCore(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:2000000000.+self.now,zone=lambda:'UTC');core.face_preview_seq=0;core.face_projection_seq=0;return core
    def tearDown(self):self.core.close();self.tmp.cleanup()
    def audit(self):return self.core.tokens.db.execute('SELECT event,subject FROM audit ORDER BY seq').fetchall()
    def test_null_row_resolves_to_default_and_persists_revisions(self):
        owner=self.core.owner_principal
        self.assertEqual(self.core.read_face(owner),(0,None));self.assertEqual(self.core.face_document(self.core.kiosk_principal,schema=2),('r0',DEFAULT2,None))
        self.assertEqual(self.core.face_document(self.core.kiosk_principal),('r1',DEFAULT,None)) # API3: the projection (sequence tag) of today's face
        doc=fixture('valid/cycle-motion.json');self.assertEqual(self.core.save_face(owner,doc,0),{'revision':1})
        self.core.close();self.core=self.open()
        self.assertEqual(self.core.read_face(self.core.kiosk_principal),(1,two(doc)));self.assertEqual(self.core.face_tag(schema=2),'r1')
    def test_stale_revision_conflicts_and_invalid_never_writes(self):
        owner=self.core.owner_principal;self.core.save_face(owner,default(),0)
        with self.assertRaises(C.Refused)as cm:self.core.save_face(owner,default(),0)
        self.assertEqual((cm.exception.status,cm.exception.code),(409,'face_revision_changed'))
        for name,doc,expect in vectors():
            with self.assertRaises(C.Refused)as cm:self.core.save_face(owner,doc,1)
            self.assertEqual((cm.exception.status,cm.exception.code,cm.exception.at),(400,expect['error'],expect['at']),name)
        with self.assertRaises(C.Refused)as cm:self.core.save_face(owner,default(),True)
        self.assertEqual(cm.exception.code,'face_fields');self.assertEqual(self.core.read_face(owner)[0],1)
        self.assertEqual(self.core.save_settings(owner,{'units':'C','idleSleepSec':60},0),{'revision':1}) # separate revisions
    def test_history_trim_revert_and_reset(self):
        owner=self.core.owner_principal
        for n in range(12):
            doc=default();doc['containers'][6]['w']=120+n;self.core.save_face(owner,doc,n);self.now+=1
        history=self.core.face_history(owner)
        self.assertEqual([h['revision']for h in history],list(range(12,2,-1)));self.assertEqual(history[0]['ts'],2000000000.+1011)
        with self.assertRaises(C.Refused)as cm:self.core.revert_face(owner,12,2)
        self.assertEqual((cm.exception.status,cm.exception.code),(400,'face_history_unknown'))
        self.assertEqual(self.core.revert_face(owner,12,3),{'revision':13});self.assertEqual(self.core.read_face(owner)[1]['pages'][0]['containers'][6]['w'],122)
        with self.assertRaises(C.Refused)as cm:self.core.revert_face(owner,12,5)
        self.assertEqual(cm.exception.code,'face_revision_changed')
        self.assertEqual(self.core.reset_face(owner,13),{'revision':14});self.assertEqual(self.core.read_face(owner),(14,None))
        self.core.save_face(owner,default(),14);self.assertEqual(self.core.revert_face(owner,15,14),{'revision':16});self.assertEqual(self.core.read_face(owner),(16,None))
        self.assertEqual(len(self.core.face_history(owner)),10)
        events=[e for e in self.audit()if e[0].startswith('face.')]
        self.assertEqual([e[0]for e in events].count('face.saved'),13);self.assertIn(('face.reverted','13'),events);self.assertIn(('face.reset','14'),events)
        for row in self.core.tokens.db.execute('SELECT event,subject FROM audit'):
            self.assertNotIn('containers',''.join(row));self.assertNotIn('keep-clear',row[1])
            if row[0].startswith('face.'):self.assertTrue(row[1].isdigit())
    def test_kiosk_reads_but_never_writes(self):
        kiosk=self.core.kiosk_principal
        self.assertEqual(self.core.read_face(kiosk),(0,None))
        for call in (lambda:self.core.save_face(kiosk,default(),0),lambda:self.core.reset_face(kiosk,0),lambda:self.core.revert_face(kiosk,0,1),
                     lambda:self.core.preview_face(kiosk,default()),lambda:self.core.clear_preview(kiosk),lambda:self.core.face_history(kiosk),
                     lambda:self.core.read_face(object()),lambda:self.core.face_document(object())):
            with self.assertRaises(C.Refused)as cm:call()
            self.assertEqual(cm.exception.status,403)
        self.assertEqual(self.core.read_face(kiosk),(0,None))
    def test_preview_ttl_and_tag_transitions(self):
        owner=self.core.owner_principal;doc=fixture('valid/cycle-motion.json')
        self.assertEqual(self.core.face_tag(schema=2),'r0');self.assertEqual(self.core.preview_state(),{'active':False,'expiresInS':0})
        self.assertEqual(self.core.preview_face(owner,doc),{'expiresInS':120})
        self.assertEqual(self.core.face_tag(),'p1');self.assertEqual(self.core.face_document(self.core.kiosk_principal),('p1',doc,120000))
        self.now+=119.5;self.assertEqual(self.core.preview_state(),{'active':True,'expiresInS':1})
        self.assertEqual(self.core.face_document(self.core.kiosk_principal)[2],500)
        self.now+=.5;self.assertEqual(self.core.face_tag(schema=2),'r0');self.assertEqual(self.core.face_document(self.core.kiosk_principal,schema=2),('r0',DEFAULT2,None))
        self.core.preview_face(owner,doc);self.core.preview_face(owner,default());self.assertEqual(self.core.face_tag(),'p3')
        self.assertEqual(self.core.face_document(self.core.kiosk_principal)[1],DEFAULT)
        with self.assertRaises(C.Refused)as cm:self.core.preview_face(owner,patched(default(),[{'op':'replace','path':'/theme/font','value':'x'}]))
        self.assertEqual((cm.exception.code,cm.exception.at),('face_fields','theme.font'));self.assertEqual(self.core.face_tag(),'p3')
        self.assertEqual(self.core.clear_preview(owner),{});self.assertEqual(self.core.face_tag(schema=2),'r0')
        self.core.save_face(owner,doc,0);self.assertEqual(self.core.face_tag(schema=2),'r1')
        previewed=[e for e in self.audit()if e[0]=='face.previewed'];self.assertEqual(previewed,[('face.previewed','1'),('face.previewed','2')]) # throttled 1/10 s
        self.core.close();self.core=self.open();self.assertEqual(self.core.face_tag(schema=2),'r1') # restart clears the slot
    def test_preview_expires_in_ms_counts_down_on_the_preview_clock_and_never_renews(self):
        owner=self.core.owner_principal;kiosk=self.core.kiosk_principal;doc=fixture('valid/cycle-motion.json')
        self.core.save_face(owner,default(),0);self.assertEqual(self.core.face_document(kiosk,schema=2),('r1',DEFAULT2,None))
        self.core.preview_face(owner,doc);seen=[]
        for step in (0,.0004,1.25,30,60,28.7492):
            self.now+=step;tag,face,left=self.core.face_document(kiosk);seen.append(left)
            self.assertEqual((tag,face),('p1',doc));self.assertIs(type(left),int);self.assertTrue(1<=left<=120000)
        self.assertEqual(seen,[120000,119999,118749,88749,28749,1]) # repeated reads never renew the same preview
        self.now+=.001;self.assertEqual(self.core.face_document(kiosk,schema=2),('r1',DEFAULT2,None)) # absent after expiry
        self.assertEqual(self.core.face_tag(schema=2),'r1');self.assertIsNone(self.core.face_preview)
        self.now+=1;self.core.preview_face(owner,doc);self.assertEqual(self.core.face_document(kiosk)[0::2],('p2',120000))
    def test_preview_tags_do_not_repeat_across_daemon_generations(self):
        tags=set();bases=set()
        for _ in range(8):
            self.core.close();self.core=C.DisplayCore(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:2000000000.+self.now,zone=lambda:'UTC')
            bases.add(self.core.face_preview_seq);self.assertTrue(0<=self.core.face_preview_seq<2**31)
            self.core.preview_face(self.core.owner_principal,default());tag=self.core.face_tag()
            self.assertRegex(tag,r'^[rp][0-9]{1,12}$');self.assertNotIn(tag,tags);tags.add(tag)
        self.assertGreater(len(bases),1)
        self.core.face_preview_seq=2**31-1;self.core.preview_face(self.core.owner_principal,default());self.assertRegex(self.core.face_tag(),r'^p[0-9]{1,12}$')
    def test_successful_write_ends_preview(self):
        owner=self.core.owner_principal;kiosk=self.core.kiosk_principal;doc=fixture('valid/cycle-motion.json')
        self.core.save_face(owner,default(),0);self.core.preview_face(owner,doc)
        with self.assertRaises(C.Refused):self.core.save_face(owner,default(),0) # a refused write keeps the preview
        self.assertEqual(self.core.face_tag(),'p1')
        self.core.save_face(owner,doc,1);self.assertEqual(self.core.face_tag(schema=2),'r2');self.assertEqual(self.core.face_document(kiosk,schema=2),('r2',two(doc),None))
        self.assertEqual(self.core.preview_state(),{'active':False,'expiresInS':0})
        self.core.preview_face(owner,default());self.core.reset_face(owner,2);self.assertEqual(self.core.face_tag(schema=2),'r3')
        self.core.preview_face(owner,default());self.core.revert_face(owner,3,2);self.assertEqual(self.core.face_document(kiosk,schema=2),('r4',two(doc),None))
    def test_out_of_range_integers_refuse_not_overflow(self):
        owner=self.core.owner_principal
        for call,status,code in ((lambda:self.core.save_face(owner,default(),2**70),409,'face_revision_changed'),
                                 (lambda:self.core.save_face(owner,default(),-2**70),409,'face_revision_changed'),
                                 (lambda:self.core.reset_face(owner,2**63),409,'face_revision_changed'),
                                 (lambda:self.core.revert_face(owner,0,2**70),400,'face_history_unknown'),
                                 (lambda:self.core.save_settings(owner,{'units':'C','idleSleepSec':60},2**70),409,'settings_revision_changed')):
            with self.assertRaises(C.Refused)as cm:call()
            self.assertEqual((cm.exception.status,cm.exception.code),(status,code))
        self.assertEqual(self.core.read_face(owner),(0,None))
    def test_existing_database_gains_face_tables(self):
        self.core.close();path=Path(self.tmp.name)/'control.sqlite';db=sqlite3.connect(path)
        db.execute('DROP TABLE face');db.execute('DROP TABLE face_history');db.commit();db.close()
        self.core=self.open();self.assertEqual(self.core.read_face(self.core.owner_principal),(0,None));self.assertEqual(self.core.face_history(self.core.owner_principal),[])

@unittest.skipIf(aiohttp is None,'aiohttp required for the HTTP adapter')
class Owner(unittest.IsolatedAsyncioTestCase):
    ORIGIN='https://mirror.test:8443'
    class Auth:
        epoch='synthetic-account-1'
        async def check(self,password=None):return self.epoch if password is None or password=='synthetic-password'else None
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=1000.
        self.service=R.Control(Path(self.tmp.name),clock=lambda:self.now,utc=lambda:2000000000.,zone=lambda:'UTC',auth=self.Auth());self.service.face_preview_seq=0;self.service.face_projection_seq=0
        self.client=TestClient(TestServer(R.create_app(self.service,origin=self.ORIGIN,networks=['127.0.0.0/8'])));await self.client.start_server()
        self.host={'Host':'mirror.test:8443','Origin':self.ORIGIN}
    async def asyncTearDown(self):await self.client.close();self.service.close();self.tmp.cleanup()
    async def call(self,method,path,data=None,headers=None,raw=None):
        if raw is not None:resp=await self.client.request(method,path,data=raw,headers=dict(headers,**{'Content-Type':'application/json'}))
        else:resp=await self.client.request(method,path,json=data,headers=headers or {'Host':'mirror.test:8443'})
        return resp,await resp.json()
    async def login(self):
        resp,body=await self.call('POST','/owner/login',{'password':'synthetic-password'},self.host);self.assertEqual(resp.status,200)
        return {**self.host,'Cookie':resp.headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':body['csrf']}
    async def test_read_needs_session_and_same_origin(self):
        resp,body=await self.call('GET','/owner/face',headers=self.host);self.assertEqual((resp.status,body),(401,{'error':'owner_login_required'}))
        owner=await self.login()
        resp,body=await self.call('GET','/owner/face',headers=dict(owner,Origin='https://evil.test'));self.assertEqual((resp.status,body),(403,{'error':'same_origin_required'}))
        bare={k:v for k,v in owner.items()if k!='Origin'}
        resp,_=await self.call('GET','/owner/face',headers=bare);self.assertEqual(resp.status,403)
        resp,body=await self.call('GET','/owner/face',headers=dict(bare,**{'Sec-Fetch-Site':'same-origin'}));self.assertEqual(resp.status,200)
        self.assertEqual(set(body),{'revision','isDefault','face','default','catalog','history','preview','warnings','mirrorTime','nowShowing'})
        self.assertEqual((body['revision'],body['isDefault'],body['face'],body['default'],body['catalog'],body['history'],body['preview']),
                         (0,True,DEFAULT2,DEFAULT2,fixture('catalog.json'),[],{'active':False,'expiresInS':0}))
        self.assertEqual(body['warnings'],[{'warning':'keep_clear_crossed','at':'pages[0].containers[2]'}])
        self.assertEqual(body['mirrorTime'],{'epochS':2000000000,'tz':'UTC','clockValid':True})
        self.assertEqual(body['nowShowing'],{'source':'schedule-prediction','page':'home','asleep':False,'why':'home','nextBoundary':None,'motion':'not-applied'})
    async def test_mutations_need_cookie_origin_and_csrf(self):
        change={'revision':0,'face':default()}
        routes=[('PUT','/owner/face',change),('POST','/owner/face/reset',{'revision':0}),('POST','/owner/face/revert',{'revision':0,'to':1}),
                ('POST','/owner/face/preview',{'face':default()}),('POST','/owner/face/preview/clear',{})]
        for method,path,data in routes:
            resp,body=await self.call(method,path,data,self.host);self.assertEqual((resp.status,body),(401,{'error':'owner_login_required'}),path)
        owner=await self.login()
        for method,path,data in routes:
            resp,body=await self.call(method,path,data,{k:v for k,v in owner.items()if k!='X-CSRF-Token'});self.assertEqual((resp.status,body),(403,{'error':'csrf_required'}),path)
            resp,body=await self.call(method,path,data,dict(owner,**{'X-CSRF-Token':'0'*64}));self.assertEqual(resp.status,403,path)
            resp,body=await self.call(method,path,data,dict(owner,Origin='https://evil.test'));self.assertEqual((resp.status,body),(403,{'error':'csrf_required'}),path)
            resp,body=await self.call(method,path,data,{k:v for k,v in owner.items()if k!='Origin'});self.assertEqual(resp.status,403,path)
        self.assertEqual(self.service.read_face(self.service.owner_principal),(0,None));self.assertEqual(self.service.face_tag(schema=2),'r0')
    async def test_save_conflict_wrapper_and_refusal_pointer(self):
        owner=await self.login();doc=fixture('valid/cycle-motion.json')
        resp,body=await self.call('PUT','/owner/face',{'revision':0,'face':doc},owner);self.assertEqual((resp.status,body),(200,{'revision':1,'warnings':[]}))
        resp,body=await self.call('PUT','/owner/face',{'revision':0,'face':doc},owner);self.assertEqual((resp.status,body),(409,{'error':'face_revision_changed'}))
        for bad in ({'revision':1},{'revision':1,'face':doc,'x':1},{'revision':True,'face':doc},{'revision':1,'face':[]},{'revision':'1','face':doc}):
            resp,body=await self.call('PUT','/owner/face',bad,owner);self.assertEqual((resp.status,body),(400,{'error':'face_fields'}))
        resp,body=await self.call('PUT','/owner/face',None,owner,raw=b'{"revision":1,"revision":1,"face":{}}');self.assertEqual((resp.status,body),(400,{'error':'duplicate_field'}))
        resp,body=await self.call('PUT','/owner/face',None,owner,raw=b'{"revision":1,"face":{"schema":NaN}}');self.assertEqual(resp.status,400)
        resp=await self.client.put('/owner/face',data=b'{"revision":1,"face":"'+b'x'*65536+b'"}',headers=dict(owner,**{'Content-Type':'application/json'}));self.assertEqual(resp.status,413)
        for name,vector,expect in vectors():
            resp,body=await self.call('PUT','/owner/face',{'revision':1,'face':vector},owner)
            self.assertEqual((resp.status,body),(400,expect),name)
        resp,body=await self.call('PUT','/owner/face',{'revision':1,'face':default()},owner)
        self.assertEqual((resp.status,body),(200,{'revision':2,'warnings':[{'warning':'keep_clear_crossed','at':'pages[0].containers[2]'}]}))
        resp,body=await self.call('GET','/owner/face',headers=owner)
        self.assertEqual((body['revision'],body['isDefault'],[h['revision']for h in body['history']]),(2,False,[2,1]))
    async def test_reset_revert_preview_and_clear(self):
        owner=await self.login();doc=fixture('valid/cycle-motion.json')
        await self.call('PUT','/owner/face',{'revision':0,'face':doc},owner)
        resp,body=await self.call('POST','/owner/face/reset',{'revision':1},owner);self.assertEqual((resp.status,body),(200,{'revision':2}))
        resp,body=await self.call('POST','/owner/face/revert',{'revision':2,'to':9},owner);self.assertEqual((resp.status,body),(400,{'error':'face_history_unknown'}))
        resp,body=await self.call('POST','/owner/face/revert',{'revision':2,'to':1.0},owner);self.assertEqual((resp.status,body),(400,{'error':'face_fields'}))
        resp,body=await self.call('POST','/owner/face/revert',{'revision':2,'to':1},owner);self.assertEqual((resp.status,body),(200,{'revision':3}))
        self.assertEqual(self.service.read_face(self.service.owner_principal),(3,two(doc)))
        resp,body=await self.call('POST','/owner/face/reset',{'revision':2},owner);self.assertEqual((resp.status,body),(409,{'error':'face_revision_changed'}))
        resp,body=await self.call('POST','/owner/face/preview',{'face':default()},owner)
        self.assertEqual((resp.status,body),(200,{'expiresInS':120,'warnings':[{'warning':'keep_clear_crossed','at':'pages[0].containers[2]'}]}))
        self.assertEqual(self.service.face_tag(),'p1')
        resp,body=await self.call('GET','/owner/face',headers=owner);self.assertEqual(body['preview'],{'active':True,'expiresInS':120})
        resp,body=await self.call('POST','/owner/face/preview',{'face':patched(default(),[{'op':'remove','path':'/containers/5'}])},owner)
        self.assertEqual((resp.status,body),(400,{'error':'face_slot_invalid','at':'containers'}))
        resp,body=await self.call('POST','/owner/face/preview/clear',{'x':1},owner);self.assertEqual((resp.status,body),(400,{'error':'face_fields'}))
        resp,body=await self.call('POST','/owner/face/preview/clear',{},owner);self.assertEqual((resp.status,body),(200,{}))
        self.assertEqual(self.service.face_tag(schema=2),'r3')
    async def test_pointer_is_bounded_and_static_editor_files(self):
        self.assertEqual(R.refusal_body(C.Refused(400,'face_fields','')),{'error':'face_fields','at':''})
        self.assertEqual(R.refusal_body(C.Refused(400,'face_fields','containers[2].visibility.fadeInMs')),{'error':'face_fields','at':'containers[2].visibility.fadeInMs'})
        for at in ('a'*129,'containers[2].<script>','x y',None,7):self.assertEqual(R.refusal_body(C.Refused(400,'face_fields',at)),{'error':'face_fields'})
        self.assertEqual(R.refusal_body(C.Refused(401,'owner_login_required')),{'error':'owner_login_required'})
        for path,mime in (('/face.js','text/javascript'),('/face-model.js','text/javascript'),('/face.css','text/css')):
            resp=await self.client.get(path,headers={'Host':'mirror.test:8443'});self.assertEqual((resp.status,resp.content_type),(200,mime))
            self.assertEqual(await resp.read(),(BASE/'site'/path[1:]).read_bytes());self.assertIn("script-src 'self'",resp.headers['Content-Security-Policy'])

@unittest.skipIf(aiohttp is None,'aiohttp required for the HTTP adapter')
class Kiosk(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.now=1000.;self.sock=str(Path(self.tmp.name)/'kiosk.sock')
        (Path(self.tmp.name)/'state').mkdir(mode=0o700)
        self.core=R.Control(Path(self.tmp.name)/'state',clock=lambda:self.now,utc=lambda:2000000000.,zone=lambda:'UTC',auth=object());self.core.face_preview_seq=0;self.core.face_projection_seq=0
    async def asyncTearDown(self):self.core.close();self.tmp.cleanup()
    async def serve(self,uid):
        runner=web.AppRunner(R.create_kiosk_app(self.core,uid=uid));await runner.setup();await web.UnixSite(runner,self.sock).start();return runner
    async def get(self,path):
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=self.sock))as s:
            async with s.get('http://localhost'+path)as r:return r.status,await r.json()
    async def test_display_carries_face_tag_and_face_follows_it(self):
        runner=await self.serve(os.getuid())
        try:
            status,body=await self.get('/display');self.assertEqual((status,body['face_tag']),(200,'r1')) # API3: projection sequence
            self.assertEqual(await self.get('/face'),(200,{'tag':'r1','face':DEFAULT,'expires_in_ms':None}))
            self.assertEqual(await self.get('/face?schema=2'),(200,{'tag':'r0','face':DEFAULT2,'expires_in_ms':None}))
            doc=fixture('valid/cycle-motion.json');self.core.preview_face(self.core.owner_principal,doc)
            self.assertEqual((await self.get('/display'))[1]['face_tag'],'p1');self.assertEqual(await self.get('/face'),(200,{'tag':'p1','face':doc,'expires_in_ms':120000}))
            self.now+=100.5;self.assertEqual(await self.get('/face'),(200,{'tag':'p1','face':doc,'expires_in_ms':19500}))
            self.now+=19.5;self.assertEqual(await self.get('/face'),(200,{'tag':'r1','face':DEFAULT,'expires_in_ms':None}))
            self.core.save_face(self.core.owner_principal,doc,0)
            self.assertEqual((await self.get('/display'))[1]['face_tag'],'r2');self.assertEqual(await self.get('/face'),(200,{'tag':'r2','face':doc,'expires_in_ms':None}))
            self.assertEqual((await self.get('/display?schema=2'))[1]['face_tag'],'r1');self.assertEqual(await self.get('/face?schema=2'),(200,{'tag':'r1','face':two(doc),'expires_in_ms':None}))
        finally:await runner.cleanup()
    async def test_wrong_peer_uid_refused(self):
        runner=await self.serve(os.getuid()+1)
        try:
            for path in ('/face','/display'):self.assertEqual(await self.get(path),(403,{'error':'kiosk_peer_required'}))
        finally:await runner.cleanup()

class LumenosWeb(unittest.TestCase):
    def serve(self,control):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        server=ThreadingHTTPServer(('127.0.0.1',0),WEB.handler(Path(folder.name),b'{"version":"1.0.0","files":[]}',b'{}',control=control))
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(lambda:(server.shutdown(),server.server_close(),thread.join(2)))
        return f'http://127.0.0.1:{server.server_port}'
    def fetch(self,url,headers={'Host':'127.0.0.1:8080'}):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=headers))as r:return r.status,json.loads(r.read())
        except urllib.error.HTTPError as e:return e.code,None
    def test_api_face_proxies_fixed_path_with_host_check_and_bounds(self):
        calls=[];reply={'tag':'r3','face':DEFAULT}
        def control(method,path,payload=None):calls.append((method,path,payload));return reply
        url=self.serve(control)
        self.assertEqual(self.fetch(url+'/api/face'),(200,{'tag':'r3','face':DEFAULT}));self.assertEqual(calls,[('GET','/face',None)])
        self.assertEqual(self.fetch(url+'/api/face',{'Host':'evil.test'})[0],403);self.assertEqual(self.fetch(url+'/api/face?x=1',{})[0],403);self.assertEqual(len(calls),1)
        for good in ({'tag':'p12','face':DEFAULT,'expires_in_ms':120000},{'tag':'p12','face':DEFAULT,'expires_in_ms':1},{'tag':'r4','face':DEFAULT,'expires_in_ms':None},{'tag':'r4','face':DEFAULT}):
            reply=good;self.assertEqual(self.fetch(url+'/api/face'),(200,good)) # passed through unchanged, legacy shape too
        for bad in ({'tag':'x1','face':{}},{'tag':'r1'},{'tag':'r1','face':[]},{'tag':'r'+'1'*13,'face':{}},{'tag':'r1','face':{},'extra':1},{'tag':'r1','face':{'pad':'x'*65536}},
                    {'tag':'p1','face':{},'expires_in_ms':1,'extra':1},{'tag':'p1','face':{},'expires_in_ms':0},{'tag':'p1','face':{},'expires_in_ms':120001},
                    {'tag':'p1','face':{},'expires_in_ms':-5},{'tag':'p1','face':{},'expires_in_ms':1.5},{'tag':'p1','face':{},'expires_in_ms':'100'},{'tag':'p1','face':{},'expires_in_ms':True},
                    {'tag':'p1','face':{},'expires_in_ms':[1]},{'face':{},'expires_in_ms':None},[]):
            reply=bad;self.assertEqual(self.fetch(url+'/api/face')[0],503,bad if len(json.dumps(bad))<200 else 'oversize')
        def broken(method,path,payload=None):raise ValueError('control reply refused')
        self.assertEqual(self.fetch(self.serve(broken)+'/api/face')[0],503)
    def test_display_reply_passes_face_tag_through(self):
        url=self.serve(lambda method,path,payload=None:{'display':{'schema':1,'generation':'g','seq':1,'entries':[]},'face_tag':'p7'})
        self.assertEqual(self.fetch(url+'/api/display')[1]['face_tag'],'p7')
    def test_control_request_allowlist_cap_and_non_200(self):
        with self.assertRaisesRegex(ValueError,'control operation refused'):WEB.control_request('GET','/face?x=1',socket_path='/nonexistent')
        with self.assertRaisesRegex(ValueError,'control operation refused'):WEB.control_request('POST','/face',socket_path='/nonexistent')
        with self.assertRaises(OSError):WEB.control_request('GET','/face',socket_path='/nonexistent/kiosk.sock') # allowed, then the socket is absent
        replies={}
        class Upstream(BaseHTTPRequestHandler):
            def do_GET(self):
                status,body=replies['next'];self.send_response(status);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def log_message(self,*args):pass
        class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
            daemon_threads=True
            def get_request(self):request,_=super().get_request();return request,('local',0)
        with tempfile.TemporaryDirectory()as folder:
            path=str(Path(folder)/'kiosk.sock');server=Server(path,Upstream);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with mock.patch.object(WEB.pwd,'getpwnam',return_value=mock.Mock(pw_uid=os.getuid())):
                    replies['next']=(200,json.dumps({'tag':'r1','face':DEFAULT}).encode())
                    self.assertEqual(WEB.control_request('GET','/face',socket_path=path),{'tag':'r1','face':DEFAULT})
                    for reply in ((500,b'{"error":"x"}'),(403,b'{}'),(200,json.dumps({'tag':'r1','face':{'pad':'x'*65536}}).encode())):
                        replies['next']=reply
                        with self.assertRaisesRegex(ValueError,'control reply refused'):WEB.control_request('GET','/face',socket_path=path)
                    replies['next']=(200,json.dumps({'pad':'x'*70000}).encode()) # the 1 MiB display cap is unchanged
                    self.assertEqual(len(WEB.control_request('GET','/display',socket_path=path)['pad']),70000)
            finally:server.shutdown();server.server_close();thread.join(2)

class OpenAPIAndPackaging(unittest.TestCase):
    def test_openapi_binds_face_routes_schemas_and_unix_path(self):
        O=load('face_openapi',BASE/'openapi_spec.py');doc=O.build(BASE/'display-v1.json');paths=doc['paths'];schemas=doc['components']['schemas']
        self.assertEqual(schemas['Face'],fixture('face.schema.json'));self.assertEqual(schemas['FacePages'],fixture('face-pages.schema.json'))
        self.assertEqual(paths['/owner/face']['get']['security'],[{'ownerSession':[]}])
        for path,method,schema in [('/owner/face','put','FaceChange'),('/owner/face/reset','post','FaceReset'),('/owner/face/revert','post','FaceRevert'),
                                   ('/owner/face/preview','post','FacePreview'),('/owner/face/preview/clear','post','Empty')]:
            op=paths[path][method];self.assertEqual(op['security'],[{'ownerSession':[],'csrfToken':[]}],path)
            self.assertIn({'name':'Origin','in':'header','required':True},[{k:p[k]for k in ('name','in','required')}for p in op['parameters']])
            self.assertEqual(op['requestBody']['content']['application/json']['schema'],{'$ref':'#/components/schemas/'+schema})
        self.assertEqual(paths['/owner/face']['put']['requestBody']['content']['application/json']['schema'],{'$ref':'#/components/schemas/FaceChange'})
        for path,mime in (('/face.js','text/javascript'),('/face-model.js','text/javascript'),('/face.css','text/css')):self.assertIn(mime,paths[path]['get']['responses']['200']['content'])
        self.assertIn('get',doc['x-local-unix-routes']['/face']);self.assertNotIn('/face',paths)
        self.assertIn('at',schemas['Error']['properties']);self.assertIn('containers_overlap',schemas['Error']['x-face-error-codes'])
        self.assertTrue({'face_too_large','face_revision_changed','face_history_unknown'}<=set(schemas['Error']['x-face-error-codes']))
    @unittest.skipIf(aiohttp is None,'aiohttp required for the HTTP adapter')
    def test_openapi_route_parity_includes_face(self):
        O=load('face_openapi_parity',BASE/'openapi_spec.py');doc=O.build(BASE/'display-v1.json')
        with tempfile.TemporaryDirectory()as folder:
            core=R.Control(Path(folder),auth=object(),utc=lambda:2000000000.)
            try:
                app=R.create_app(core,origin='https://mirror.test:8443',networks=['127.0.0.0/8'])
                actual={(r.resource.canonical,r.method.lower())for r in app.router.routes()}
                self.assertTrue({('/owner/face','get'),('/owner/face','put'),('/owner/face/preview/clear','post'),('/face-model.js','get')}<=actual)
                self.assertEqual(actual,{(p,m)for p,ops in doc['paths'].items()for m in ops})
                local={(r.resource.canonical,r.method.lower())for r in R.create_kiosk_app(core,uid=1).router.routes()}
                self.assertEqual(local,{(p,m)for p,ops in doc['x-local-unix-routes'].items()for m in ops});self.assertIn(('/face','get'),local)
            finally:core.close()
    def test_stage_files_and_overlay_ship_face(self):
        S=load('face_stage',BASE/'stage-control.py')
        self.assertTrue({'face.py','site/face.js','site/face-model.js','site/face.css'}<=set(S.FILES))
        with tempfile.TemporaryDirectory()as d:
            d=Path(d);helper=d/'arm64';helper.write_bytes(b'\x7fELF\x02\x01'+bytes(12)+(183).to_bytes(2,'little')+bytes(100))
            rows=S.stage(d/'overlay',helper)
            for f in ('face.py','site/face.js','site/face-model.js','site/face.css'):self.assertIn('usr/local/lib/lumenos-control/'+f,rows)
            api=json.loads((d/'overlay/usr/local/lib/lumenos-control/site/openapi.json').read_text());self.assertIn('/owner/face',api['paths'])
            # Installed layout is flat: the staged contract must find the staged face.py beside it.
            flat=d/'overlay/usr/local/lib/lumenos-control';staged=load('face_staged_contract',flat/'contract.py')
            self.assertEqual(Path(staged.FACE.__spec__.origin).resolve(),(flat/'face.py').resolve())
    def test_ci_checks_run_every_control_suite_node_tests_and_fixture_manifest(self):
        script=(ROOT/'scripts/build-system.sh').read_text();checks=script.split('if [[ "$MODE" == checks ]]; then',1)[1].split('\nfi\n',1)[0]
        for required in ('for suite in tests/test_control_*.py; do','export LUMENOS_REQUIRE_TRANSPORT=1',"python3 -I -c 'import aiohttp'",
                         'node --test tests/face-model.test.mjs','sha256sum --strict --quiet -c MANIFEST.sha256'):self.assertIn(required,checks)
        workflow=(ROOT/'.github/workflows/checks.yml').read_text()
        self.assertIn('python3-aiohttp',workflow);self.assertIn('libpam0g-dev',workflow);self.assertIn('bash scripts/build-system.sh --mode checks',workflow)

if __name__=='__main__':unittest.main()
