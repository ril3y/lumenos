// Owner-site face model against the shared face vectors (spec 3, 15) and the I7 simulator rules. node --test tests/face-model.test.mjs
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,readdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
const here=path.dirname(fileURLToPath(import.meta.url)),dir=path.join(here,'fixtures/face');
const M=await import(path.join(here,'../services/lumenos-control/server/site/face-model.js'));
const json=f=>JSON.parse(readFileSync(path.join(dir,f),'utf8'));
const catalog=json('catalog.json'),base={default:json('valid/default.json')};
const tokens=p=>p.split('/').slice(1).map(t=>t.replace(/~1/g,'/').replace(/~0/g,'~'));
function patch(doc,ops){doc=structuredClone(doc);for(const op of ops){assert.ok(['add','remove','replace'].includes(op.op),op.op);
  const t=tokens(op.path),last=t.pop();let parent=doc;for(const k of t)parent=parent[Array.isArray(parent)?Number(k):k];
  if(Array.isArray(parent)){const i=last==='-'?parent.length:Number(last);if(op.op==='add')parent.splice(i,0,op.value);else if(op.op==='remove')parent.splice(i,1);else parent[i]=op.value;}
  else if(op.op==='remove')delete parent[last];else parent[last]=op.value;}return doc;}

test('every valid fixture validates',()=>{for(const f of readdirSync(path.join(dir,'valid')))assert.equal(M.validate(json('valid/'+f),catalog),null,f);});
test('every invalid vector gives exactly its expect',()=>{const files=readdirSync(path.join(dir,'invalid')).filter(f=>f.endsWith('.json'));assert.ok(files.length>=27,files.length);
  for(const f of files){const v=json('invalid/'+f);assert.deepEqual(M.validate(patch(base[v.base],v.patch),catalog),v.expect,f);}});
test('default warns exactly once for the keep-clear guide; cycle-motion has no warnings',()=>{
  assert.deepEqual(M.warnings(base.default,catalog),[{warning:'keep_clear_crossed',at:'containers[2]'}]);assert.deepEqual(M.warnings(json('valid/cycle-motion.json'),catalog),[]);});
test('an invalid face has no warnings, like the server: the error is shown instead',()=>{
  const d=patch(base.default,[{op:'replace',path:'/containers/3/x',value:529},{op:'replace',path:'/containers/3/w',value:304}]);assert.notEqual(M.validate(d,catalog),null);assert.deepEqual(M.warnings(d,catalog),[]);});
test('no face-gap rule remains: an ordinary box over the old gap is valid when no guide is placed',()=>{
  const d=patch(base.default,[{op:'remove',path:'/containers/6'}]);assert.equal(M.validate(d,catalog),null);assert.deepEqual(M.warnings(d,catalog),[]);});
test('slots and guides may overlap anything; shared edges are not overlap',()=>{
  const d=patch(base.default,[{op:'replace',path:'/containers/5/y',value:1500},{op:'replace',path:'/containers/6/x',value:700}]);assert.equal(M.validate(d,catalog),null);
  const edge=patch(base.default,[{op:'replace',path:'/containers/3/x',value:530},{op:'replace',path:'/containers/3/w',value:304}]);assert.equal(M.validate(edge,catalog),null);
  assert.deepEqual(M.validate(patch(base.default,[{op:'replace',path:'/containers/3/x',value:529},{op:'replace',path:'/containers/3/w',value:304}]),catalog),{error:'containers_overlap',at:'containers[3]'});});
test('integers: booleans and fractions are refused; bounds are inclusive',()=>{
  for(const [p,v,ok] of [['/containers/2/x',60,true],['/containers/2/x',59,false],['/containers/2/x',60.5,false],['/containers/2/h',56,false],['/theme/clockWeight',true,false],['/containers/0/visibility/fadeOutMs',10000,true],['/containers/0/visibility/fadeOutMs',10100,false]]){
    const r=M.validate(patch(base.default,[{op:'replace',path:p,value:v}]),catalog);assert.equal(r===null,ok,p+'='+v+' '+JSON.stringify(r));}});
test('luminance and contrast follow WCAG',()=>{assert.equal(M.luminance('#000000'),0);assert.equal(M.luminance('#ffffff'),1);
  assert.ok(Math.abs(M.contrast('#ffffff')-21)<1e-9);assert.ok(M.luminance('#555555')<0.30);assert.ok(M.luminance('#f4f2ee')>=0.30);
  assert.ok(M.tintSafe({color:'#1a1208',alphaPct:6}));assert.ok(!M.tintSafe({color:'#ffffff',alphaPct:2}));});
test('canonical JSON is sorted and compact',()=>{assert.equal(M.canonical({b:1,a:[{d:null,c:'é'}]}),'{"a":[{"c":"\\u00e9","d":null}],"b":1}');});
test('snapping: column edges, band lines, then the 8 px rhythm',()=>{const t=M.snapTargets({containers:[]},-1);
  assert.deepEqual(M.snapMove({x:304,y:877,w:560,h:131},t).rect,{x:306,y:876,w:560,h:131});
  assert.equal(M.snapMove({x:100,y:445,w:200,h:200},t).rect.y,440);
  const r=M.snapResize({x:60,y:60,w:470,h:380},'e',t);assert.equal(r.rect.w,468);assert.deepEqual(r.guides.x,[528]);});
test('a palette drop makes a free, valid, minimum-size container',()=>{const d=structuredClone(base.default);
  const c=M.newContainer(d,catalog,'clock',{x:540,y:1200});assert.ok(c);assert.equal(c.id,'c-1');assert.ok(c.w>=300&&c.h>=112);
  d.containers.push(c);d.containers[2].apps.shift();assert.equal(M.validate(d,catalog),null,JSON.stringify(M.validate(d,catalog)));
  assert.equal(M.overlapping(d,catalog,d.containers.length-1,c).length,0);});
test('fit at each scale follows the drop order (I7)',()=>{const now=base.default.containers[2];
  assert.deepEqual(M.fit(now,catalog,1).dropped,[]);assert.deepEqual(M.fit(now,catalog,1.25).dropped.map(d=>d.app+':'+d.why),['brief:scale']);
  assert.deepEqual(M.fit(now,catalog,1.5).dropped.map(d=>d.app+':'+d.why),['greeting:scale','brief:scale']);
  const tight={...now,h:200};assert.deepEqual(M.fit(tight,catalog,1).dropped.map(d=>d.app+':'+d.why),['greeting:space','date:space','brief:space']);});
test('cycle-motion glance cycles every 5 s, skips empty apps, pauses and restarts at 0 (I7)',()=>{
  const g=json('valid/cycle-motion.json').containers[1],dwell=g.cycle.dwellS*1000,all=g.apps.map(a=>M.hasData(a.app,'typical'));
  let s=M.cycleStep(null,0,all,false,dwell);assert.equal(s.index,0);s=M.cycleStep(s,4999,all,false,dwell);assert.equal(s.index,0);
  s=M.cycleStep(s,5000,all,false,dwell);assert.equal(s.index,1);s=M.cycleStep(s,10000,all,false,dwell);assert.equal(s.index,2);s=M.cycleStep(s,15000,all,false,dwell);assert.equal(s.index,0);
  s=M.cycleStep(s,16000,all,true,dwell);assert.ok(s.paused);s=M.cycleStep(s,30000,all,false,dwell);assert.equal(s.index,0);assert.equal(s.since,30000);
  const none=g.apps.map(a=>M.hasData(a.app,'none'));assert.equal(M.cycleStep(null,0,none,false,dwell).index,-1);
  assert.equal(M.cycleStep({index:0,since:0},5000,[true,false,true],false,dwell).index,2);});
test('presence tri-state, visibility formula and fade choice (I7)',()=>{const b=json('valid/cycle-motion.json').containers[3];
  const snap={fresh:true,source:'pir',presenceStatus:'fresh',presenceAge:10};
  assert.equal(M.presenceSignal(snap,30),'present');assert.equal(M.presenceSignal({...snap,presenceAge:30},30),'present');assert.equal(M.presenceSignal({...snap,presenceAge:31},30),'absent');
  for(const bad of [{...snap,fresh:false},{...snap,source:'sim'},{...snap,presenceAge:null},{...snap,presenceStatus:'stale'}])assert.equal(M.presenceSignal(bad,30),'unknown');
  const sim={awake:true,quiet:false,stage:false,yielded:false};
  assert.equal(M.shown(b,{...sim,sig:'present'}),true);assert.equal(M.shown(b,{...sim,sig:'absent'}),false);assert.equal(M.shown(b,{...sim,sig:'unknown'}),true);
  assert.equal(M.shown({...b,visibility:{...b.visibility,onUnknown:'hide'}},{...sim,sig:'unknown'}),false);assert.equal(M.shown(b,{...sim,sig:'present',quiet:true}),false);
  assert.equal(M.fadeMs(b.visibility,true),1500);assert.equal(M.fadeMs(b.visibility,false),3000);});
test('foreground yield: ordinary boxes over Main plus occluded apps',()=>{const d=base.default;
  assert.equal(M.yielded(d.containers[1],d,catalog,true),true);assert.equal(M.yielded(d.containers[2],d,catalog,true),false);assert.equal(M.yielded(d.containers[1],d,catalog,false),false);});
/* Footer fit parity: footer-fit.json is the renderer measured in Chromium (UI repo tests/face-footer-fit-browser.py); the editor must
   predict the same data-fit level, the same dropped apps and the same overflow for every box and text scale. */
const footer=json('footer-fit.json');
const footerBox=(g,h)=>({id:'footer',x:60,y:1860-h,w:g.w,h,z:2,mode:g.mode,align:'start',cycle:g.mode==='cycle'?{dwellS:600,crossfadeMs:0}:null,visibility:{...M.VISIBILITY},apps:g.apps});
test('catalog ladder is the measured renderer ladder',()=>{assert.deepEqual(catalog.ladder,footer.ladder);});
test('editor fit == renderer fit for every measured footer box (ladder before drops)',()=>{let n=0;const bad=[];
  for(const g of footer.cases)for(const [h,level,dropped,overflow] of g.results){const f=M.fit(footerBox(g,h),catalog,g.scale),got=[f.level,f.dropped.map(d=>d.app),f.overflow];n++;
    if(JSON.stringify(got)!==JSON.stringify([level,dropped,overflow]))bad.push({mode:g.mode,w:g.w,apps:g.apps.map(a=>a.app).join('+'),scale:g.scale,h,want:[level,dropped,overflow],got});}
  assert.deepEqual(bad.slice(0,10),[],`${bad.length} of ${n} boxes differ`);assert.ok(n>=1000,n);});
test("Riley's footer (960 x 264, forecast 5 + tides with curve) keeps the tide curve at Compact and Standard",()=>{
  const c=footerBox({w:960,mode:'stack',apps:[{app:'forecast',opts:{days:5}},{app:'tides',opts:{showCurve:true}}]},264);
  for(const s of [0.85,1]){const f=M.fit(c,catalog,s),v=M.ladderView(catalog,f.level);assert.deepEqual(f.dropped,[],String(s));assert.deepEqual(f.shown,[0,1]);assert.equal(f.overflow,false);assert.ok(v.curve>0);}
  assert.equal(M.fit(c,catalog,1).level,7);assert.equal(M.fit(c,catalog,0.85).level,4);
  assert.deepEqual(M.ladderView(catalog,7),{level:7,days:3,icons:false,lows:false,station:false,oneLine:true,curve:56});
  assert.deepEqual(M.fit(c,catalog,1.5).dropped.map(d=>d.app+':'+d.why),['tides:space']);});

/* Schema 2: pages, schedules and motion (face-pages spec section 8). The same vectors as the server and the renderer. */
const pages={three:json('pages/valid/three-pages.json'),limits:json('pages/valid/limits.json')};
const pageBase=name=>({'three-pages':pages.three,limits:pages.limits})[name];
test('schema 2: every valid document validates, limits is over 16 KiB',()=>{for(const f of readdirSync(path.join(dir,'pages/valid')))assert.equal(M.validate(json('pages/valid/'+f),catalog),null,f);
  assert.ok(M.canonical(pages.limits).length>16384);assert.equal(M.LIMITS2.bytes,49152);});
test('schema 2: every invalid vector gives exactly its expect',()=>{const files=readdirSync(path.join(dir,'pages/invalid')).filter(f=>f.endsWith('.json'));assert.equal(files.length,71);
  for(const f of files){const v=json('pages/invalid/'+f);assert.deepEqual(M.validate(patch(pageBase(v.base),v.patch),catalog),v.expect,f);}});
test('schema 1 normalizes to exactly the migrated fixture; schema-1 refusals keep schema-1 pointers',()=>{
  for(const f of readdirSync(path.join(dir,'valid'))){const one=json('valid/'+f),two=json('pages/migrated/'+f);assert.deepEqual(M.normalize(one),two,f);assert.equal(M.validate(two,catalog),null,f);}
  assert.deepEqual(M.DEFAULT_RULES,json('pages/migrated/default.json').rules);assert.deepEqual(M.normalize(pages.three),pages.three);});
test('schema 2 warnings: keep-clear per page and overlapping windows',()=>{assert.deepEqual(M.warnings(pages.three,catalog),[{warning:'keep_clear_crossed',at:'pages[0].containers[2]'}]);
  const d=structuredClone(pages.three);d.rules.windows.push({page:'hello',start:'09:30',end:'11:00',days:[5,6]},{page:'hello',start:'11:00',end:'12:00',days:[0,1,2,3,4,5,6]});
  assert.deepEqual(M.warnings(d,catalog),[{warning:'keep_clear_crossed',at:'pages[0].containers[2]'},{warning:'window_overlap',at:'rules.windows[1]'}]);});
test('rules vectors: local time from epoch + zone, then activePage',()=>{let n=0;
  for(const f of readdirSync(path.join(dir,'rules')).filter(f=>f.endsWith('.json'))){const v=json('rules/'+f),face=json(v.face);
    for(const c of v.cases){n++;const rules=c.rules||v.rules||face.rules,lt=c.localTime;
      assert.deepEqual(M.localTime(lt.epochS,lt.tz),{day:lt.day,minute:lt.minute},f+': '+c.name);
      assert.deepEqual(M.activePage(face,lt,c.presence,c.latch,rules),c.expect,f+': '+c.name);}}
  assert.equal(n,88);assert.deepEqual(M.localTime(1797863400,'Nowhere/Atlantis'),M.localTime(1797863400,'UTC'));});
test('pages: add blank copies Home slot rects, duplicate allocates a new id, rename, move keeps Home first',()=>{let d=structuredClone(pages.three);
  const blank=M.addPage(d,catalog,'Evening');assert.equal(blank.id,'evening');assert.deepEqual(d.pages.at(-1).containers.map(c=>c.id),['main','toasts']);
  const home=d.pages[0].containers;assert.deepEqual(d.pages.at(-1).containers.map(c=>[c.x,c.y,c.w,c.h]),[home[0],home[5]].map(c=>[c.x,c.y,c.w,c.h]));assert.equal(M.validate(d,catalog),null);
  const dup=M.duplicatePage(d,1);assert.equal(dup.id,'morning-2');assert.equal(dup.name,'Morning copy');assert.deepEqual(dup.containers,d.pages[1].containers);assert.equal(M.validate(d,catalog),null);
  assert.equal(M.pageId(d,'Évening!!'),'evening-2');assert.equal(M.pageId(d,'42'),'page');assert.equal(M.pageId(d,'x'.repeat(40)).length,24);
  assert.equal(M.movePage(d,1,-1),false);assert.equal(M.movePage(d,0,1),false);assert.equal(M.movePage(d,1,1),true);assert.deepEqual(d.pages.map(p=>p.id),['home','hello','morning','evening','morning-2']);
  assert.equal(M.validate(d,catalog),null);assert.equal(M.addPage(d,catalog,'Six').id,'six');assert.equal(M.addPage(d,catalog,'Seven'),null);});
test('pages: deleting a page removes its windows and clears the motion page in the same document; Home cannot be deleted',()=>{const d=structuredClone(pages.three);
  d.rules.windows.push({page:'hello',start:'12:00',end:'13:00',days:[0]});assert.equal(M.removePage(d,0),false);
  assert.equal(M.removePage(d,2),true);assert.deepEqual(d.pages.map(p=>p.id),['home','morning']);assert.equal(d.rules.motion.page,null);assert.deepEqual(d.rules.windows.map(w=>w.page),['morning']);
  const h=json('pages/valid/motion-home.json');assert.equal(M.validate(h,catalog),null);assert.equal(M.removePage(h,2),true);assert.equal(h.rules.motion.page,'home'); // only a motion page that pointed at the deleted page is cleared
  assert.equal(M.validate(d,catalog),null);assert.equal(M.removePage(d,1),true);assert.deepEqual(d.rules.windows,[]);assert.equal(M.validate(d,catalog),null);});
test('apps: move between boxes, onto new glass, and reorder inside a box',()=>{const d=structuredClone(base.default),cs=d.containers;
  assert.equal(M.moveApp(d,catalog,2,3,3,0),true);assert.deepEqual(cs[2].apps.map(a=>a.app),['clock','greeting','date']);assert.deepEqual(cs[3].apps.map(a=>a.app),['brief','weather-now']);
  assert.equal(M.validate(d,catalog),null);assert.equal(M.moveApp(d,catalog,0,0,2,0),false);assert.equal(M.moveApp(d,catalog,2,0,5,0),false); // slots never take part
  assert.equal(M.moveApp(d,catalog,2,0,2,1),false); // same box: reorder instead
  const one=structuredClone(base.default);assert.equal(M.moveApp(one,catalog,1,0,2,4),true); // the wordmark joins now; its emptied box goes
  assert.deepEqual(one.containers.map(c=>c.id),['main','now','weather','footer','toasts','keep-clear']);assert.deepEqual(one.containers[1].apps.map(a=>a.app),['clock','greeting','date','brief','wordmark']);
  assert.equal(M.validate(one,catalog),null);assert.equal(M.moveApp(one,catalog,3,0,1,0),true);assert.equal(M.moveApp(one,catalog,3,0,1,0),false); // a box holds at most six apps
  const free=structuredClone(base.default);free.containers.splice(4,1);const n=M.moveToNew(free,catalog,2,3,{x:540,y:1700});assert.ok(n);assert.deepEqual(n.apps.map(a=>a.app),['brief']);
  assert.deepEqual(free.containers[2].apps.map(a=>a.app),['clock','greeting','date']);assert.equal(M.validate(free,catalog),null);
  assert.equal(M.reorderApp(cs[2],0,1),true);assert.deepEqual(cs[2].apps.map(a=>a.app),['greeting','clock','date']);assert.equal(M.reorderApp(cs[2],0,-1),false);});
test('schedule text and the 24 h strip per weekday',()=>{const r=pages.three.rules;
  assert.equal(M.rangeText(r.windows[0]),'9:00–10:00 weekdays');assert.equal(M.rangeText(r.sleep),'22:30–6:30 every day');assert.equal(M.rangeText({start:'21:00',end:'02:00',days:[5,6]}),'21:00–2:00 Fri, Sat');
  assert.equal(M.rangeText({start:'08:00',end:'09:00',days:[0,6]}),'8:00–9:00 weekends');
  const strip=M.dayStrip(pages.three,1);assert.deepEqual(strip,[{from:0,to:390,kind:'sleep'},{from:390,to:540,kind:'home'},{from:540,to:600,kind:'window',page:'morning'},{from:600,to:1350,kind:'home'},{from:1350,to:1440,kind:'sleep'}]);
  assert.deepEqual(M.dayStrip(pages.three,0).map(s=>s.kind),['sleep','home','sleep']);});
