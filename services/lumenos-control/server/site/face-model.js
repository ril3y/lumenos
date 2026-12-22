/* Face document model for the owner-site editor. Pure (no DOM): validation that mirrors the server (spec 3.2 as amended by 15;
   schema 2 per the face-pages spec section 8), page selection (activePage, identical to face.py and the renderer on the shared
   rules vectors), page/app editing helpers, geometry and snapping, and the preview simulator that follows the renderer's fit,
   cycle and presence rules (spec I7). */
export const CANVAS={w:1080,h:1920},SAFE={x0:60,y0:60,x1:1020,y1:1860},BANDS=[440,1440,1860],SCALES=[0.85,1,1.25,1.5],RHYTHM=8,COLUMN=82;
export const COLUMNS=Array.from({length:12},(_,i)=>[60+i*COLUMN,118+i*COLUMN]);
export const LIMITS={containers:12,placements:24,bytes:16384,apps:6,minW:120,minH:56};
export const LIMITS2={bytes:49152,pages:6,windows:12,containers:60,placements:90};
export const DEFAULT_RULES={sleep:{enabled:false,start:'22:30',end:'06:30',days:[0,1,2,3,4,5,6],wakeOnMotion:false},windows:[],motion:{page:null,holdS:60,fadeInMs:600,fadeOutMs:1500}};
export const HOME='home',WEEK=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'],SAME_EVENT_S=1;
export const SLOT_RECT={'agent-main':{w:[600,960],h:[480,1800]},toasts:{w:[480,960],h:[120,480]}};
export const STAGE={y:30,h:140};
export const PRESETS=['scene','warm','cool','amber','mono','custom'],WEIGHTS=[200,250,300,400,500,600],FONTS=['manrope'];
export const SCENE={ink:'#f4f2ee',soft:'#a9a6a0',accent:'#e8c27a'};
export const TITLES={clock:'Clock',greeting:'Greeting',date:'Date',brief:'Brief','weather-now':'Weather now',forecast:'Forecast',tides:'Tides',wordmark:'Wordmark','agent-main':'Agent foreground',toasts:'Toast area','keep-clear':'Keep clear'};
export const BLURBS={clock:'The time, in three sizes.',greeting:'Good morning, afternoon or evening.',date:'Today’s date.',brief:'Your agent’s one- to three-line brief.','weather-now':'Current temperature and conditions.',forecast:'Three to five days ahead.',tides:'Next tide, with an optional curve.',wordmark:'The LumenOS mark.','agent-main':'Where agents’ cards appear. System slot.',toasts:'Where agent notifications appear. System slot.','keep-clear':'A zone to keep empty, like your face. Draws nothing.'};
/* Option schemas (face.schema.json $defs/a-*): e = enum, i = [min,max] integer, b = boolean. */
export const OPTS={clock:{size:{e:['display','hero','title']},format:{e:['locale','12h','24h']}},greeting:{},date:{style:{e:['long','short']}},brief:{lines:{i:[1,3]}},
  'weather-now':{showRange:{b:1},showDescription:{b:1}},forecast:{days:{i:[3,5]}},tides:{showCurve:{b:1}},wordmark:{show:{e:['onwake','always','never']}},'agent-main':{},toasts:{max:{i:[1,3]}},'keep-clear':{}};
export const OPT_DEFAULTS={clock:{size:'hero',format:'locale'},greeting:{},date:{style:'long'},brief:{lines:2},'weather-now':{showRange:true,showDescription:true},forecast:{days:5},tides:{showCurve:true},wordmark:{show:'onwake'},'agent-main':{},toasts:{max:3},'keep-clear':{}};
export const OPT_LABELS={size:'Size',format:'Format',style:'Style',lines:'Lines',showRange:'Show high and low',showDescription:'Show description',days:'Days',showCurve:'Show tide curve',show:'Show',max:'Most at once',
  display:'Display (150)',hero:'Hero (120)',title:'Title (64)',locale:'Mirror locale','12h':'12-hour','24h':'24-hour',long:'Long',short:'Short',onwake:'On wake',always:'Always',never:'Never'};
export const VISIBILITY={when:'always',holdS:30,fadeInMs:0,fadeOutMs:0,onUnknown:'show'};

const HEX=/^#[0-9a-f]{6}$/,ID=/^[a-z][a-z0-9-]{0,23}$/,TIME=/^([01][0-9]|2[0-3]):[0-5][0-9]$/;
const isInt=v=>typeof v==='number'&&Number.isInteger(v),isObj=v=>v!==null&&typeof v==='object'&&!Array.isArray(v),has=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const join=(at,k)=>at?at+'.'+k:k;
class Refusal{constructor(error,at){this.error=error;this.at=at;}}
const fail=(error,at)=>{throw new Refusal(error,at);};
/* Like the server's schema walk: present keys in input order (unknown key, else its value), then missing required keys. */
function walk(o,at,spec,code='face_fields'){if(!isObj(o))fail(code,at);for(const k of Object.keys(o)){if(!has(spec,k))fail(code,join(at,k));spec[k](o[k],join(at,k));}for(const k of Object.keys(spec))if(!has(o,k))fail(code,join(at,k));}
const int=(v,at,lo,hi,step)=>{if(!isInt(v)||v<lo||v>hi||(step&&v%step))fail('face_fields',at);};
const oneOf=(v,at,list)=>{if(!list.includes(v))fail('face_fields',at);};
const hex=(v,at)=>{if(typeof v!=='string'||!HEX.test(v))fail('face_fields',at);};

/* Canonical JSON as the server sizes it: sorted keys, compact, non-ASCII escaped. */
export function canonical(v){if(Array.isArray(v))return '['+v.map(canonical).join(',')+']';if(isObj(v))return '{'+Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+canonical(v[k])).join(',')+'}';
  return JSON.stringify(v).replace(/[\u0080-￿]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));}
export function luminance(h){const c=[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4);return 0.2126*c[0]+0.7152*c[1]+0.0722*c[2];}
export const contrast=h=>(luminance(h)+0.05)/0.05;
export const CONTRAST_FLOOR={ink:0.30,soft:0.175,accent:0.175};
export const tintSafe=t=>!t||luminance(t.color)*t.alphaPct/100<=0.004;
export const scaleKey=s=>String(s);

export function kind(c,catalog){const apps=(c&&c.apps)||[];if(apps.some(a=>catalog.apps[a.app]&&catalog.apps[a.app].slot))return 'slot';if(apps.some(a=>catalog.apps[a.app]&&catalog.apps[a.app].role==='guide'))return 'guide';return 'ordinary';}
export const slotApp=(c,catalog)=>{const a=(c.apps||[]).find(a=>catalog.apps[a.app]&&catalog.apps[a.app].slot);return a?a.app:null;};
export function minW(a,catalog){const c=catalog.apps[a.app];if(!c)return LIMITS.minW;if(c.minWPerDay)return c.minWPerDay*((a.opts&&a.opts.days)||5);return isObj(c.minW)?c.minW[a.opts.size]:c.minW;}
export function minH(a,catalog,scale){const c=catalog.apps[a.app];if(!c)return LIMITS.minH;const m=a.app==='clock'?c.minH[a.opts.size]:c.minH;return m[scaleKey(scale)];}
const dropsAt=(a,catalog,scale)=>{const d=catalog.apps[a.app]&&catalog.apps[a.app].dropAtScale;return d!==null&&d!==undefined&&d<=scale;};
export const intersects=(a,b)=>a.x<b.x+b.w&&b.x<a.x+a.w&&a.y<b.y+b.h&&b.y<a.y+a.h;

const I=(lo,hi,step)=>(v,at)=>int(v,at,lo,hi,step),E=list=>(v,at)=>oneOf(v,at,list),K=c=>(v,at)=>{if(v!==c)fail('face_fields',at);},N=f=>(v,at)=>{if(v!==null)f(v,at);},O=spec=>(v,at)=>walk(v,at,spec);
const LIST=(lo,hi,item)=>(v,at)=>{if(!Array.isArray(v)||v.length<lo||v.length>hi)fail('face_fields',at);v.forEach((x,i)=>item(x,`${at}[${i}]`));};
const APP=O({app:(v,at)=>{if(typeof v!=='string')fail('face_fields',at);},opts:(v,at)=>{if(!isObj(v))fail('face_fields',at);}});
const CONTAINER=O({id:(v,at)=>{if(typeof v!=='string'||!ID.test(v))fail('face_fields',at);},x:I(60,900),y:I(60,1804),w:I(120,960),h:I(56,1800),z:I(0,20),mode:E(['stack','cycle']),align:E(['start','center','end']),
  cycle:N(O({dwellS:I(3,600),crossfadeMs:I(0,2000,100)})),visibility:O({when:E(['always','presence']),holdS:I(5,3600),fadeInMs:I(0,10000,100),fadeOutMs:I(0,10000,100),onUnknown:E(['show','hide'])}),apps:LIST(1,LIMITS.apps,APP)});
/* Phase 2. The containers count is phase 6, so only the schema minimum applies here. */
const THEME=O({preset:E(PRESETS),colors:N(O({ink:hex,soft:hex,accent:hex})),font:E(FONTS),clockWeight:E(WEIGHTS),tint:N(O({color:hex,alphaPct:I(1,8)}))});
const FIELDS={schema:K(1),canvas:O({w:K(1080),h:K(1920)}),theme:THEME,containers:LIST(2,Infinity,CONTAINER)};
const fields=d=>walk(d,'',FIELDS);
/* Schema-2 phase 2: shape only. Page count, page id pattern, names, window count, times and day items are later phases. */
const STR=(v,at)=>{if(typeof v!=='string')fail('face_fields',at);},BOOL=(v,at)=>{if(typeof v!=='boolean')fail('face_fields',at);},ARR=(v,at)=>{if(!Array.isArray(v))fail('face_fields',at);};
const FIELDS2={schema:K(2),canvas:O({w:K(1080),h:K(1920)}),theme:THEME,pages:LIST(0,Infinity,O({id:STR,name:STR,containers:LIST(2,Infinity,CONTAINER)})),
  rules:O({sleep:O({enabled:BOOL,start:STR,end:STR,days:ARR,wakeOnMotion:BOOL}),windows:LIST(0,Infinity,O({page:STR,start:STR,end:STR,days:ARR})),
    motion:O({page:N(STR),holdS:I(5,3600),fadeInMs:I(0,5000,100),fadeOutMs:I(0,5000,100)})})};
function options(a,at){const spec=OPTS[a.app]||{},code='face_option_invalid';
  walk(a.opts,at,Object.fromEntries(Object.entries(spec).map(([k,s])=>[k,(v,p)=>{if(s.e&&!s.e.includes(v))fail(code,p);if(s.i&&(!isInt(v)||v<s.i[0]||v>s.i[1]))fail(code,p);if(s.b&&typeof v!=='boolean')fail(code,p);}])),code);}

/* Schema-1 phases 3-14 over one container list; every `at` gets `prefix`. Returns [containers, placements]. */
function boxes(cs,catalog,prefix='',missing=['face_slot_invalid','containers']){const each=f=>cs.forEach((c,i)=>f(c,`${prefix}containers[${i}]`,i));
  each((c,at)=>c.apps.forEach((a,j)=>{if(!has(catalog.apps,a.app))fail('face_app_unknown',`${at}.apps[${j}].app`);}));
  each((c,at)=>c.apps.forEach((a,j)=>options(a,`${at}.apps[${j}].opts`)));
  const ids=new Set();each((c,at)=>{if(ids.has(c.id))fail('face_id_duplicate',at+'.id');ids.add(c.id);});
  const n=cs.reduce((n,c)=>n+c.apps.length,0);if(cs.length>LIMITS.containers||n>LIMITS.placements)fail('face_limit',prefix+'containers');
  const seen=new Set();each((c,at)=>c.apps.forEach((a,j)=>{if(catalog.apps[a.app].role==='guide')return;if(seen.has(a.app))fail('face_app_duplicate',`${at}.apps[${j}].app`);seen.add(a.app);}));
  each((c,at)=>{if(kind(c,catalog)==='ordinary')return;if(c.apps.length!==1)fail('face_slot_invalid',at+'.apps');if(c.mode!=='stack')fail('face_slot_invalid',at+'.mode');
    if(c.cycle!==null)fail('face_slot_invalid',at+'.cycle');if(c.visibility.when!=='always')fail('face_slot_invalid',at+'.visibility.when');});
  for(const s of ['agent-main','toasts'])if(!seen.has(s))fail(missing[0],missing[1]);
  each((c,at)=>{if(c.x+c.w>SAFE.x1)fail('face_rect_invalid',at+'.w');if(c.y+c.h>SAFE.y1)fail('face_rect_invalid',at+'.h');});
  each((c,at)=>{const r=SLOT_RECT[slotApp(c,catalog)];if(!r)return;if(c.w<r.w[0]||c.w>r.w[1])fail('face_rect_invalid',at+'.w');if(c.h<r.h[0]||c.h>r.h[1])fail('face_rect_invalid',at+'.h');});
  each((c,at,i)=>{if(kind(c,catalog)!=='ordinary')return;for(let k=0;k<i;k++)if(kind(cs[k],catalog)==='ordinary'&&intersects(cs[k],c))fail('containers_overlap',at);});
  each((c,at)=>{if(c.w<Math.max(...c.apps.map(a=>minW(a,catalog))))fail('face_too_small',at+'.w');});
  each((c,at)=>{const need=c.mode==='cycle'?Math.max(...c.apps.map(a=>minH(a,catalog,1.5))):(a=>a?minH(a,catalog,1.5):0)(c.apps.find(a=>!dropsAt(a,catalog,1.5)));if(c.h<need)fail('face_too_small',at+'.h');});
  each((c,at)=>{if(c.mode==='cycle'){if(c.cycle===null)fail('face_timing',at+'.cycle');if(c.apps.length<2)fail('face_timing',at+'.apps');}else if(c.cycle!==null)fail('face_timing',at+'.cycle');});
  return [cs.length,n];}
function themeChecks(t){if((t.preset==='custom')!==(t.colors!==null))fail('face_fields','theme.colors');
  if(t.colors)for(const k of ['ink','soft','accent'])if(luminance(t.colors[k])<CONTRAST_FLOOR[k])fail('face_contrast','theme.colors.'+k);
  if(!tintSafe(t.tint))fail('face_tint','theme.tint');}
export const schema1=d=>isObj(d)&&d.schema===1;
function check(d,catalog){if(!schema1(d))return check2(d,catalog);
  if(canonical(d).length>LIMITS.bytes)fail('face_too_large','');
  fields(d);boxes(d.containers,catalog);themeChecks(d.theme);}
/* A page name: 1-24 code points, no C0/C1 controls, line/paragraph separators or lone surrogates, not only spaces. */
export function pageName(v){const cps=[...v].map(c=>c.codePointAt(0));
  return cps.length>0&&cps.length<=24&&cps.some(c=>c!==32)&&!cps.some(c=>c<32||(c>=127&&c<160)||c===0x2028||c===0x2029||(c>=0xd800&&c<=0xdfff));}
function days(list,at){if(!list.length)fail('face_rule_invalid',at);const seen=new Set();list.forEach((d,k)=>{if(!isInt(d)||d<0||d>6||seen.has(d))fail('face_rule_invalid',`${at}[${k}]`);seen.add(d);});}
function range(r,at){for(const k of ['start','end'])if(!TIME.test(r[k]))fail('face_rule_invalid',at+'.'+k);if(r.start===r.end)fail('face_rule_invalid',at+'.end');days(r.days,at+'.days');}
function check2(d,catalog){
  if(canonical(d).length>LIMITS2.bytes)fail('face_too_large','');
  walk(d,'',FIELDS2);const ps=d.pages;
  if(!ps.length)fail('face_home_required','pages');if(ps.length>LIMITS2.pages)fail('face_limit','pages');if(ps[0].id!==HOME)fail('face_home_required','pages[0].id');
  const ids=new Set();ps.forEach((p,i)=>{if(!ID.test(p.id))fail('face_page_invalid',`pages[${i}].id`);if(!pageName(p.name))fail('face_page_invalid',`pages[${i}].name`);
    if(ids.has(p.id))fail('face_page_duplicate',`pages[${i}].id`);ids.add(p.id);});
  const totals=ps.map((p,i)=>boxes(p.containers,catalog,`pages[${i}].`,['face_page_slot_missing',`pages[${i}].containers`]));
  if(totals.reduce((n,t)=>n+t[0],0)>LIMITS2.containers||totals.reduce((n,t)=>n+t[1],0)>LIMITS2.placements)fail('face_limit','pages');
  themeChecks(d.theme);
  const r=d.rules,target=id=>id!==HOME&&ids.has(id);range(r.sleep,'rules.sleep');
  if(r.windows.length>LIMITS2.windows)fail('face_rule_invalid','rules.windows');
  r.windows.forEach((w,j)=>{if(!target(w.page))fail('face_rule_invalid',`rules.windows[${j}].page`);range(w,`rules.windows[${j}]`);});
  if(r.motion.page!==null&&!ids.has(r.motion.page))fail('face_rule_invalid','rules.motion.page');/* any page, Home included */
}
/* null when valid, else exactly {error, at} as the server would reply. */
export function validate(doc,catalog){try{check(doc,catalog);return null;}catch(e){if(e instanceof Refusal)return {error:e.error,at:e.at};throw e;}}
/* Editor notes; never refusals. keep_clear_crossed and window_overlap match the server's warnings[] entries; like the server, an invalid
   face has no notes (its error is shown instead). hidden_until_presence is the editor's own note and comes last. */
function crossing(cs,catalog,prefix){const out=[],guides=cs.filter(c=>kind(c,catalog)==='guide');
  cs.forEach((c,i)=>{if(kind(c,catalog)!=='guide'&&guides.some(g=>intersects(g,c)))out.push({warning:'keep_clear_crossed',at:`${prefix}containers[${i}]`});});return out;}
function hidden(cs,prefix){const out=[];cs.forEach((c,i)=>{if(c.visibility&&c.visibility.when==='presence'&&c.visibility.onUnknown==='hide')out.push({warning:'hidden_until_presence',at:`${prefix}containers[${i}].visibility.onUnknown`});});return out;}
export function warnings(doc,catalog){if(validate(doc,catalog))return [];
  if(schema1(doc))return [...crossing(doc.containers,catalog,''),...hidden(doc.containers,'')];
  const out=doc.pages.flatMap((p,i)=>crossing(p.containers,catalog,`pages[${i}].`)),ws=doc.rules.windows.map(week);
  ws.forEach((w,j)=>{if(ws.slice(0,j).some(o=>[...w].some(m=>o.has(m))))out.push({warning:'window_overlap',at:`rules.windows[${j}]`});});
  return [...out,...doc.pages.flatMap((p,i)=>hidden(p.containers,`pages[${i}].`))];}
/* Schema 1 becomes schema 2: one Home page, rules off. A schema-2 document is returned as a copy. */
export function normalize(d){if(!schema1(d))return clone(d);return {schema:2,canvas:clone(d.canvas),theme:clone(d.theme),pages:[{id:HOME,name:'Home',containers:clone(d.containers)}],rules:clone(DEFAULT_RULES)};}

/* Which page shows (tests/fixtures/face/rules/README.md). Pure: callers pass local time, presence and the previous latch. */
export const minutes=t=>Number(t.slice(0,2))*60+Number(t.slice(3));
export function contains(r,day,minute){const s=minutes(r.start),e=minutes(r.end);
  return s<e?r.days.includes(day)&&s<=minute&&minute<e:(r.days.includes(day)&&minute>=s)||(r.days.includes((day+6)%7)&&minute<e);}
export function week(r){const s=minutes(r.start),e=minutes(r.end),out=new Set(),add=(a,b)=>{for(let m=a;m<b;m++)out.add(m);};
  for(const d of r.days){if(s<e)add(d*1440+s,d*1440+e);else{add(d*1440+s,d*1440+1440);add((d+1)%7*1440,(d+1)%7*1440+e);}}return out;}
const ZONE_PARTS={weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'};
/* {day: 0=Sunday..6, minute} of UTC epoch seconds in the Mirror's IANA zone (UTC when the zone is unknown). */
export function localTime(epochS,tz){let f;try{f=new Intl.DateTimeFormat('en-US',{timeZone:tz,...ZONE_PARTS});}catch{f=new Intl.DateTimeFormat('en-US',{timeZone:'UTC',...ZONE_PARTS});}
  const p=Object.fromEntries(f.formatToParts(new Date(epochS*1000)).map(x=>[x.type,x.value]));return {day:WEEK.indexOf(p.weekday),minute:(Number(p.hour)%24)*60+Number(p.minute)};}
const finite=v=>typeof v==='number'&&Number.isFinite(v);
export function nextLatch(rules,presence,latch){const mono=presence.monoS,gen=presence.generation;
  const keep=latch&&latch.generation===gen&&latch.deadlineMonoS>mono?latch:null;
  if(presence.state!=='present'&&presence.state!=='absent')return keep;
  const event=finite(presence.eventMonoS)?presence.eventMonoS:finite(presence.lastMotionAgeS)?mono-presence.lastMotionAgeS:null;
  if(event===null||event>mono)return keep;if(keep&&event<=keep.eventMonoS+SAME_EVENT_S)return keep;
  const deadline=event+rules.motion.holdS;if(deadline<=mono)return keep;return {generation:gen,eventMonoS:event,deadlineMonoS:deadline};}
export function nextBoundary(rules,day,minute){let best=null;
  for(const r of [...(rules.sleep.enabled?[rules.sleep]:[]),...rules.windows]){const s=minutes(r.start),e=minutes(r.end);
    for(const d of r.days)for(const [ed,em] of [[d,s],[(d+(e<s?1:0))%7,e]]){let delta=((ed-day+7)%7)*1440+em-minute;if(delta<=0)delta+=10080;best=best===null?delta:Math.min(best,delta);}}
  return best;}
export function activePage(face,local,presence,latch,rules=face.rules){const home=face.pages[0].id,motion=rules.motion.page,next=nextLatch(rules,presence,latch),moving=next!==null;
  const out=(page,asleep,why,boundary)=>({page,asleep,why,nextLatch:next,nextBoundary:boundary});
  if(!local.clockValid)return motion&&moving?out(motion,false,'motion',null):out(home,false,'clock',null);
  const {day,minute}=local,boundary=nextBoundary(rules,day,minute),w=rules.windows.find(x=>contains(x,day,minute)),window=w?w.page:null,sleep=rules.sleep;
  if(sleep.enabled&&contains(sleep,day,minute)&&!(sleep.wakeOnMotion&&moving))return out(window||home,true,'sleep',boundary);
  if(motion&&moving)return out(motion,false,'motion',boundary);return window?out(window,false,'window',boundary):out(home,false,'home',boundary);}

/* Pages (editor). Ids are stable references; renaming changes only the name. */
export const PAGE_NAME_MAX=24;
export const trimName=v=>[...String(v).replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g,'').trim()].slice(0,PAGE_NAME_MAX).join('');
export function pageId(doc,name){let base=String(name).normalize('NFKD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^[^a-z]+/,'').slice(0,24).replace(/-+$/,'');
  if(!base)base='page';const ids=new Set(doc.pages.map(p=>p.id));if(!ids.has(base))return base;
  for(let n=2;;n++){const tail='-'+n,id=base.slice(0,24-tail.length).replace(/-+$/,'')+tail;if(!ids.has(id))return id;}}
/* A blank page holds copies of Home's two system slots, so agent cards and toasts land in the same place. */
export function addPage(doc,catalog,name){if(doc.pages.length>=LIMITS2.pages)return null;const label=trimName(name)||'Page';
  const page={id:pageId(doc,label),name:label,containers:clone(doc.pages[0].containers.filter(c=>kind(c,catalog)==='slot'))};doc.pages.push(page);return page;}
export function duplicatePage(doc,i){if(doc.pages.length>=LIMITS2.pages)return null;const p=doc.pages[i];
  const page={id:pageId(doc,p.name),name:trimName(p.name+' copy'),containers:clone(p.containers)};doc.pages.push(page);return page;}
/* Deleting a page removes its windows and clears the motion page in the same document, so one save carries all of it. */
export function removePage(doc,i){if(i<=0||i>=doc.pages.length)return false;const id=doc.pages[i].id;doc.pages.splice(i,1);
  doc.rules.windows=doc.rules.windows.filter(w=>w.page!==id);if(doc.rules.motion.page===id)doc.rules.motion.page=null;return true;}
export function movePage(doc,i,d){const j=i+d;if(i<=0||j<=0||j>=doc.pages.length)return false;[doc.pages[i],doc.pages[j]]=[doc.pages[j],doc.pages[i]];return true;}

/* Apps (editor): move a placed app to another box or onto empty glass; reorder inside a box. A box emptied by a move goes. */
export function moveApp(doc,catalog,from,j,to,k){const cs=doc.containers,a=cs[from],b=cs[to];
  if(!a||!b||from===to||kind(a,catalog)!=='ordinary'||kind(b,catalog)!=='ordinary'||!a.apps[j]||b.apps.length>=LIMITS.apps)return false;
  const [app]=a.apps.splice(j,1);b.apps.splice(Math.max(0,Math.min(k,b.apps.length)),0,app);
  if(a.mode==='cycle'&&a.apps.length<2){a.mode='stack';a.cycle=null;}if(!a.apps.length)cs.splice(from,1);return true;}
export function moveToNew(doc,catalog,from,j,at){const cs=doc.containers,a=cs[from];if(!a||kind(a,catalog)!=='ordinary'||!a.apps[j])return null;
  const before=clone(cs),[app]=a.apps.splice(j,1);if(!a.apps.length)cs.splice(from,1);else if(a.mode==='cycle'&&a.apps.length<2){a.mode='stack';a.cycle=null;}
  const c=cs.length<LIMITS.containers?newContainer(doc,catalog,app.app,at,app):null;if(!c){cs.splice(0,cs.length,...before);return null;}cs.push(c);return c;}
export function reorderApp(c,j,d){const k=j+d;if(k<0||k>=c.apps.length||j<0||j>=c.apps.length)return false;[c.apps[j],c.apps[k]]=[c.apps[k],c.apps[j]];return true;}

/* Schedules (editor): "9:00–10:00 weekdays" and the 24 h strip of one weekday (sleep dark, windows in page colour, Home the rest). */
export const clockText=t=>String(Number(t.slice(0,2)))+':'+t.slice(3);
export function daysText(list){const d=[...new Set(list)].sort((a,b)=>a-b),k=d.join();
  return k==='0,1,2,3,4,5,6'?'every day':k==='1,2,3,4,5'?'weekdays':k==='0,6'?'weekends':d.map(x=>WEEK[x]).join(', ');}
export const rangeText=r=>clockText(r.start)+'–'+clockText(r.end)+' '+daysText(r.days);
export function dayStrip(doc,day){const r=doc.rules,out=[];
  for(let m=0;m<1440;m++){const w=r.sleep.enabled&&contains(r.sleep,day,m)?null:r.windows.find(x=>contains(x,day,m));
    const seg=r.sleep.enabled&&contains(r.sleep,day,m)?{kind:'sleep'}:w?{kind:'window',page:w.page}:{kind:'home'},last=out[out.length-1];
    if(last&&last.kind===seg.kind&&last.page===seg.page)last.to=m+1;else out.push({from:m,to:m+1,...seg});}return out;}

/* Geometry */
export function overlapping(doc,catalog,index,rect){const c=doc.containers[index];if(kind(c,catalog)!=='ordinary')return [];
  return doc.containers.filter((o,i)=>i!==index&&kind(o,catalog)==='ordinary'&&intersects(o,rect)).map(o=>o.id);}
export function clampRect(r,mins={w:LIMITS.minW,h:LIMITS.minH}){const w=Math.max(mins.w,Math.min(r.w,SAFE.x1-SAFE.x0)),h=Math.max(mins.h,Math.min(r.h,SAFE.y1-SAFE.y0));
  return {x:Math.max(SAFE.x0,Math.min(r.x,SAFE.x1-w)),y:Math.max(SAFE.y0,Math.min(r.y,SAFE.y1-h)),w,h};}
export function snapTargets(doc,skip){const x=[SAFE.x0,SAFE.x1,...COLUMNS.flat()],y=[SAFE.y0,...BANDS];
  (doc.containers||[]).forEach((c,i)=>{if(i!==skip){x.push(c.x,c.x+c.w);y.push(c.y,c.y+c.h);}});return {x:[...new Set(x)],y:[...new Set(y)]};}
const rhythm=v=>SAFE.x0+Math.round((v-SAFE.x0)/RHYTHM)*RHYTHM;
function nearest(values,targets,threshold){let best=null;for(const [i,v] of values.entries())for(const t of targets){const d=t-v;if(Math.abs(d)<=threshold&&(!best||Math.abs(d)<Math.abs(best.d)))best={d,t,i};}return best;}
/* Move: shift the whole rect so its nearest edge meets a target, else onto the 8 px rhythm. */
export function snapMove(r,targets,threshold=12){const guides={x:[],y:[]},out={...r};
  const bx=nearest([r.x,r.x+r.w],targets.x,threshold);if(bx){out.x=r.x+bx.d;guides.x.push(bx.t);}else out.x=rhythm(r.x);
  const by=nearest([r.y,r.y+r.h],targets.y,threshold);if(by){out.y=r.y+by.d;guides.y.push(by.t);}else out.y=rhythm(r.y);return {rect:out,guides};}
/* Resize: only the moving edges snap. edges is a subset of 'nswe'. */
export function snapResize(r,edges,targets,threshold=12){const guides={x:[],y:[]};let {x,y,w,h}=r;
  const one=(v,ts,axis)=>{const b=nearest([v],ts,threshold);if(b){guides[axis].push(b.t);return b.t;}return rhythm(v);};
  if(edges.includes('w')){const nx=one(x,targets.x,'x');w+=x-nx;x=nx;}if(edges.includes('e'))w=one(x+w,targets.x,'x')-x;
  if(edges.includes('n')){const ny=one(y,targets.y,'y');h+=y-ny;y=ny;}if(edges.includes('s'))h=one(y+h,targets.y,'y')-y;return {rect:{x,y,w,h},guides};}
export function nextId(doc){const ids=new Set(doc.containers.map(c=>c.id));for(let n=1;;n++)if(!ids.has('c-'+n))return 'c-'+n;}
/* A new container for app at the catalog minimum at 1.5, nearest free spot to (x,y). null when there is no room. */
export function newContainer(doc,catalog,app,at={x:60,y:60},item=null){const a=item?clone(item):{app,opts:{...(OPT_DEFAULTS[app]||{})}},guide=catalog.apps[app].role==='guide';
  const w=Math.ceil(Math.max(minW(a,catalog),guide?240:LIMITS.minW)/RHYTHM)*RHYTHM,h=Math.ceil(Math.max(minH(a,catalog,1.5),guide?160:LIMITS.minH)/RHYTHM)*RHYTHM;
  const c={id:nextId(doc),x:60,y:60,w,h,z:guide?0:2,mode:'stack',align:'start',cycle:null,visibility:{...VISIBILITY},apps:[a]};
  const free=r=>guide||!doc.containers.some(o=>kind(o,catalog)==='ordinary'&&intersects(o,r));
  const start=clampRect({x:rhythm(at.x-w/2),y:rhythm(at.y-h/2),w,h});if(free(start))return {...c,...start};
  let best=null;for(let y=SAFE.y0;y+h<=SAFE.y1;y+=RHYTHM)for(let x=SAFE.x0;x+w<=SAFE.x1;x+=RHYTHM){const r={x,y,w,h};if(free(r)){const d=Math.hypot(x-start.x,y-start.y);if(!best||d<best.d)best={d,r};}}
  return best?{...c,...best.r}:null;}
export const placements=doc=>doc.containers.reduce((n,c)=>n+c.apps.length,0);
export const placed=doc=>new Set(doc.containers.flatMap(c=>c.apps.map(a=>a.app)));

/* Preview simulator (spec 5, 6.2, 6.3). */
export const SAMPLES={
  typical:{clock:'10:21',greeting:'Good morning',date:'Monday, December 21',brief:['Rain after 3 PM; take the umbrella.','Dentist at 4:30.','Package arrives tomorrow.'],weather:{temp:'71°',desc:'Overcast',range:'H 74°  L 62°'},
    forecast:[['Today','74°','62°','⛅'],['Tue','76°','63°','☀'],['Wed','71°','60°','☁'],['Thu','69°','58°','🌧'],['Fri','72°','61°','☀']],tides:{label:'Rising · High 9:59 PM',sub:'Placida'}},
  longest:{clock:'12:58',greeting:'Good afternoon',date:'Wednesday, September 30',brief:['Thunderstorms likely through the evening commute, with gusts near forty miles an hour.','Two meetings moved: the design review is now at 4:45 and the call with the contractor is tomorrow.','Recycling goes out tonight.'],
    weather:{temp:'104°',desc:'Thunderstorms and heavy rain',range:'H 104°  L 88°'},forecast:[['Today','104°','88°','⛈'],['Thu','101°','86°','⛈'],['Fri','99°','84°','🌧'],['Sat','103°','87°','⛅'],['Sun','100°','85°','☀']],tides:{label:'Falling · Low 11:58 PM',sub:'Boca Grande Pass'}},
  none:{clock:'10:21',greeting:'Good morning',date:'Monday, December 21',brief:[],weather:null,forecast:null,tides:null}};
/* Cycle skip rules: brief empty, conditions not live, tides unavailable. */
export function hasData(app,scenario){const s=SAMPLES[scenario]||SAMPLES.typical;return app==='brief'?s.brief.length>0:app==='weather-now'?!!s.weather:app==='forecast'?!!s.forecast:app==='tides'?!!s.tides:true;}
/* Footer ladder (catalog "ladder", measured from the renderer by the UI repo's tests/face-footer-fit-browser.py): a box holding the
   forecast and/or tides steps through data-fit levels 0-7 (fewer days, no icons, a shorter curve, no station, one tide line, no lows)
   before any app drops. Heights are canvas px at a text scale; the tide text wraps by box width. */
export const LEVELS=8;
export const ladderBox=(c,catalog)=>!!catalog.ladder&&c.apps.some(a=>catalog.ladder.apps.includes(a.app));
export function ladderView(catalog,level){const l=catalog.ladder;if(!l)return {level:0,days:5,icons:true,lows:true,station:true,oneLine:false,curve:98};return {level,days:l.days[level],icons:l.icons[level],lows:l.lows[level],station:l.station[level],oneLine:l.oneLine[level],curve:l.curve[level]};}
export function tideLines(catalog,scale,w,level){const l=catalog.ladder;if(l.oneLine[level])return 1;
  const runs=l.tideLines[scaleKey(scale)][l.station[level]?'station':'bare'];let n=runs[0][1];for(const [from,k] of runs)if(w>=from)n=k;return n;}
/* The height an app takes in a w-wide box at a ladder level: measured for the ladder apps, the catalog minimum for the rest. */
export function appHeight(a,catalog,scale,w,level=0){const l=catalog.ladder;
  if(l&&a.app==='forecast')return l.forecast[scaleKey(scale)][level];
  if(l&&a.app==='tides')return (a.opts&&a.opts.showCurve===false?0:l.curve[level])+tideLines(catalog,scale,w,level)*l.tideLine[scaleKey(scale)];
  return minH(a,catalog,scale);}
/* The renderer measures with 0.5 px of slack (apps/face.js fits). */
const SLACK=0.5;
/* Fit, in the renderer's order of retreat (apps/face.js fit): 1 scale drops, 2 the footer ladder (first level where everything fits),
   3 stack only: trailing apps drop, at the last level, until the rest fit, 4 clamp. Returns the level the Mirror settles on. */
export function fit(c,catalog,scale){const dropped=[],kept=[],ladder=ladderBox(c,catalog);
  c.apps.forEach((a,i)=>(dropsAt(a,catalog,scale)?dropped.push({i,app:a.app,why:'scale'}):kept.push(i)));
  const H=i=>L=>appHeight(c.apps[i],catalog,scale,c.w,L),fits=need=>need<=c.h+SLACK;
  const need=c.mode==='cycle'?(ix,L)=>Math.max(0,...ix.map(i=>H(i)(L))):(ix,L)=>ix.reduce((n,i)=>n+H(i)(L),0)+(ladder?catalog.ladder.gap[L]:0)*Math.max(0,ix.length-1);
  let level=0;
  if(ladder){while(level<LEVELS-1&&!fits(need(kept,level)))level++;}
  if(c.mode==='stack')while(kept.length>1&&!fits(need(kept,level))){const i=kept.pop();dropped.push({i,app:c.apps[i].app,why:'space'});}
  return {shown:kept,dropped:dropped.sort((a,b)=>a.i-b.i),overflow:!fits(need(kept,level)),level};}
export function cycleStep(s,now,avail,paused,dwellMs){const n=avail.length,first=from=>{for(let k=0;k<n;k++){const i=(from+k)%n;if(avail[i])return i;}return -1;};
  if(paused)return {...s,paused:true};
  if(!s||s.paused||s.index===undefined)return {index:first(0),since:now,paused:false};
  if(s.index<0||!avail[s.index])return {index:first(s.index<0?0:s.index),since:now,paused:false};
  if(now-s.since>=dwellMs)return {index:first((s.index+1)%n),since:now,paused:false};return s;}
export function presenceSignal(snap,holdS){if(snap&&snap.fresh&&snap.source!=='sim'&&snap.presenceStatus==='fresh'&&typeof snap.presenceAge==='number'&&Number.isFinite(snap.presenceAge))return snap.presenceAge<=holdS?'present':'absent';return 'unknown';}
export function shown(c,sim){const v=c.visibility;return !!(sim.awake&&!sim.quiet&&!sim.stage&&!sim.yielded&&(v.when==='always'||sim.sig==='present'||(sim.sig==='unknown'&&v.onUnknown==='show')));}
export const fadeMs=(v,showing)=>showing?v.fadeInMs:v.fadeOutMs;
export function yielded(c,doc,catalog,foreground){if(!foreground||kind(c,catalog)!=='ordinary')return false;const main=doc.containers.find(o=>slotApp(o,catalog)==='agent-main');
  return (main&&intersects(main,c))||c.apps.some(a=>(catalog.occludedByForeground||[]).includes(a.app));}
export const clone=v=>JSON.parse(JSON.stringify(v));
