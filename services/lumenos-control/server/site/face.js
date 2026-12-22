/* Face editor (spec 7; pages, schedules and motion per face-pages spec section 8). A simulated 1080x1920 artboard under one scale; the server is
   authoritative and "Preview" shows the page being edited on the Mirror. The draft is one schema-2 document: the Face view edits one page at a
   time (V() is a schema-1-shaped view sharing that page's container array), Schedules and Motion edit its rules; all three share one save bar,
   revision, undo history and conflict handling, and are mounted into the view the owner site shows.
   CSP: no inline styles or markup. Geometry, colours and timings go through CSSOM setProperty on whitelisted custom properties. */
import * as M from '/face-model.js';
const KEY='lumenos-face-draft',UNDO=100;
let ctx,root,S,els={};
function h(tag,a,...kids){const e=document.createElement(tag);for(const k of kids.flat())if(k!==null&&k!==undefined&&k!==false)e.append(k instanceof Node?k:String(k));
  for(const [k,v] of Object.entries(a||{})){if(v===undefined||v===null||v===false)continue;if(k==='class')e.className=v;else if(k==='text')e.textContent=v;else if(k.startsWith('on'))e.addEventListener(k.slice(2),v);
    else if(['value','checked','disabled','hidden','draggable'].includes(k))e[k]=v;else e.setAttribute(k,v===true?'':String(v));}return e;}
/* Re-render a container. A focused field is blurred first so its pending change commits before (not during) the swap; focus returns by id. */
function swap(el,build){const a=document.activeElement,id=a&&el.contains(a)?a.id:null;if(id&&/^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName))a.blur();
  el.replaceChildren(...build());if(id){const n=document.getElementById(id);if(n&&el.contains(n))n.focus({preventScroll:true});}}
const vars=(e,o)=>{for(const [k,v] of Object.entries(o))e.style.setProperty('--'+k,String(v));return e;};
const icon=n=>{const s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.setAttribute('class','icon');s.setAttribute('aria-hidden','true');const u=document.createElementNS(s.namespaceURI,'use');u.setAttribute('href','#'+n);s.append(u);return s;};
const ERR={face_too_large:'The face is too large to save.',face_fields:'A value is outside what the Mirror accepts.',face_app_unknown:'An app is not in the catalog.',face_option_invalid:'An app option is not valid.',
  face_id_duplicate:'Two boxes share a name.',face_limit:'Too many boxes or apps: at most 12 boxes and 24 apps.',face_app_duplicate:'Each app can be placed once.',
  face_slot_invalid:'System slots and keep-clear zones hold only themselves, never cycle and are always shown.',face_rect_invalid:'Outside the safe margin, or a system slot is the wrong size.',
  containers_overlap:'Boxes can’t overlap. Move it clear of the other box.',face_too_small:'Too small for its apps at the largest text size.',face_timing:'Cycling needs two or more apps and a dwell time.',
  face_contrast:'Too dim to read on the glass.',face_tint:'Too bright for a mirror.',face_revision_changed:'The face changed in another window.',face_history_unknown:'That revision is no longer in history.',face_preview_unavailable:'The Mirror can’t preview right now.',
  face_page_invalid:'Page names are 1 to 24 characters and not only spaces.',face_page_duplicate:'Two pages share an id.',face_home_required:'Home stays the first page.',face_page_slot_missing:'Every page keeps both system slots.',
  face_rule_invalid:'A time needs a start, a different end and at least one day, and shows a page other than Home.',face_upgrade_required:'This face has pages or schedules this editor would remove. Reload the page to edit them.'};
ERR.face_limit='Too many boxes or apps: 12 boxes and 24 apps a page, 6 pages, 60 boxes and 90 apps in all.';
const SIZES=[[0.85,'Compact'],[1,'Default'],[1.25,'Large'],[1.5,'Extra large']];
const pathOf=at=>{const m=/^pages\[(\d+)\]\.containers\[(\d+)\](.*)$/.exec(at||'');return m?{p:Number(m[1]),i:Number(m[2]),rest:m[3]}:null;};
const pg=()=>S.draft.pages[S.page],cs=()=>pg().containers,PA=()=>`pages[${S.page}].`,V=()=>({schema:1,canvas:S.draft.canvas,theme:S.draft.theme,containers:cs()});
const C=i=>cs()[i],cat=a=>S.catalog.apps[a],kind=c=>M.kind(c,S.catalog),json=v=>JSON.stringify(v);
const total=(f,d=S.draft)=>d.pages.reduce((n,p)=>n+f(p),0),boxesAll=()=>total(p=>p.containers.length),appsAll=()=>total(p=>p.containers.reduce((n,c)=>n+c.apps.length,0));
const isDirty=()=>M.canonical(S.draft)!==M.canonical(S.saved);
const nameOf=c=>{const k=kind(c);return k==='slot'?M.TITLES[M.slotApp(c,S.catalog)]:k==='guide'?'Keep clear ('+c.id+')':c.id;};
const pageAt=at=>{const m=/^pages\[(\d+)\]/.exec(at||'');return m?Number(m[1]):-1;};
const describe=r=>{const p=pathOf(r.at),n=pageAt(r.at),page=S.draft.pages[n],c=p&&page&&page.containers[p.i];
  return (page&&S.draft.pages.length>1?page.name+' · ':'')+(c?nameOf(c)+': ':'')+(/^rules\.windows\[(\d+)\]/.test(r.at||'')?'Page time '+(Number(/\[(\d+)\]/.exec(r.at)[1])+1)+': ':/^rules\.sleep/.test(r.at||'')?'Sleep time: ':/^rules\.motion/.test(r.at||'')?'Motion: ':'')+(ERR[r.error]||r.error);};
const clampSel=()=>{if(S.page>=S.draft.pages.length)S.page=S.draft.pages.length-1;if(S.sel>=cs().length)S.sel=-1;};

let boot;
const ROOTS={face:'fe',schedules:'fe-schedules',motion:'fe-motion'};
export async function mount(context){ctx=context;const view=ROOTS[context.view]?context.view:'face';root=document.getElementById(ROOTS[view]);
  if(!boot)boot=(async()=>{S={view,page:0,sel:-1,undo:[],redo:[],tab:'inspect',scale:Number(ctx.scale&&ctx.scale())||1,scenario:'typical',awake:true,sig:'present',overlay:'none',play:false,cyc:{},vis:{},last:{awake:true,overlay:'none'},
    serverAt:null,conflict:false,pending:null,confirm:null,previewUntil:0,saved:null,draft:null};
    await css();build();window.addEventListener('lumenos:signed-in',()=>{const p=S.pending;S.pending=null;if(p)p();});
    new ResizeObserver(fitBoard).observe(els.wrap);window.addEventListener('resize',fitBoard);setInterval(tick,250);setInterval(nowShowing,15000);})();
  await boot;S.view=view;place();return refresh(!!S.draft&&isDirty());}
/* One set of controls, moved into the view being shown: the save bar and checks follow the owner between Face, Schedules and Motion. */
function place(){const top=[els.bar,els.banner,els.preview,els.now];
  if(S.view==='face'){els.left.insertBefore(els.notes,els.check);root.replaceChildren(...top,els.pages,els.sim,els.main,els.live);}
  else root.replaceChildren(...top,els.notes,S.view==='schedules'?els.sched:els.motion,els.live);}
function css(){if(document.querySelector('link[href="/face.css"]'))return;const l=h('link',{rel:'stylesheet',href:'/face.css'});document.head.append(l);return new Promise(r=>{l.onload=r;l.onerror=r;});}
/* S.base is the revision the draft was edited from and the one Save sends. A kept draft over a face saved elsewhere keeps its old base and raises the conflict banner, so Save can never silently overwrite it. */
async function refresh(keepDraft){const v=await ctx.api('/owner/face');S.catalog=v.catalog;S.def=M.normalize(v.default);S.revision=v.revision;S.isDefault=v.isDefault;S.history=v.history||[];S.saved=M.normalize(v.face);
  S.savedIds=new Set(S.saved.pages.flatMap(p=>p.containers.map(c=>p.id+'/'+c.id)));if(v.preview&&v.preview.active)S.previewUntil=Date.now()+v.preview.expiresInS*1000;
  S.clock=v.mirrorTime?{...v.mirrorTime,at:Date.now()}:null;
  let draft=keepDraft?S.draft:null;if(draft&&S.base!==undefined&&S.base!==v.revision&&M.canonical(M.normalize(draft))!==M.canonical(S.saved)){S.conflict=true;ctx.status(ERR.face_revision_changed,'error');}else S.base=v.revision;
  if(!draft){try{const d=JSON.parse(sessionStorage.getItem(KEY)||'null');if(d&&d.revision===S.revision&&d.face){draft=M.normalize(d.face);ctx.status('Restored your unsaved face draft.');}}catch{}}
  if(!draft)S.conflict=false;S.draft=M.normalize(draft||S.saved);S.mark=json(S.draft);clampSel();for(const id of Object.values(ROOTS)){const r=document.getElementById(id);if(r)r.removeAttribute('aria-busy');}render();}

/* History: snapshot before each committed change. */
function commit(what){const now=json(S.draft);if(now===S.mark)return render();S.undo.push(S.mark);if(S.undo.length>UNDO)S.undo.shift();S.redo=[];S.mark=now;S.serverAt=null;if(what)announce(what);render();}
function undo(){if(!S.undo.length)return;S.redo.push(S.mark);S.mark=S.undo.pop();S.draft=JSON.parse(S.mark);clampSel();announce('Undone');render();}
function redo(){if(!S.redo.length)return;S.undo.push(S.mark);S.mark=S.redo.pop();S.draft=JSON.parse(S.mark);clampSel();announce('Redone');render();}
function persist(){try{if(isDirty())sessionStorage.setItem(KEY,json({revision:S.base,face:S.draft}));else sessionStorage.removeItem(KEY);}catch{}}
const announce=t=>{els.live.textContent='';els.live.textContent=t;};
const where=c=>`${c.id}: x ${c.x} y ${c.y} w ${c.w} h ${c.h}`;

function build(){
  els.live=h('p',{class:'fe-sr','aria-live':'polite'});
  els.state=h('p',{class:'fe-state'});els.undo=h('button',{type:'button',class:'ghost',onclick:undo,'aria-keyshortcuts':'Control+Z'},'Undo');els.redo=h('button',{type:'button',class:'ghost',onclick:redo,'aria-keyshortcuts':'Control+Shift+Z'},'Redo');
  els.mirror=h('button',{type:'button',class:'secondary',onclick:showOnMirror},'Preview');els.save=h('button',{type:'button',class:'primary',onclick:()=>save()},'Save');
  els.banner=h('div',{class:'fe-banner',hidden:true,role:'alert'});els.preview=h('div',{class:'fe-live-preview',hidden:true});
  const bar=els.bar=h('div',{class:'fe-bar'},els.state,h('div',{class:'fe-bar-actions'},els.undo,els.redo,els.mirror,els.save));
  els.now=h('p',{class:'fe-now','aria-live':'polite'});els.pages=h('div',{class:'fe-pages'});els.sched=h('div',{class:'fe-rules'});els.motion=h('div',{class:'fe-rules'});
  const sel=(label,id,opts,val,fn)=>h('label',{class:'fe-ctl',for:id},h('span',{},label),h('select',{id,onchange:e=>fn(e.target.value),value:String(val)},opts.map(([v,t])=>h('option',{value:String(v)},t))));
  els.play=h('button',{type:'button',class:'fe-toggle','aria-pressed':'false',onclick:()=>{S.play=!S.play;S.cyc={};els.play.setAttribute('aria-pressed',String(S.play));els.play.textContent=S.play?'Pause cycles':'Play cycles';renderBoard();}},'Play cycles');
  const sim=els.sim=h('div',{class:'fe-sim',role:'group','aria-label':'Simulated face'},
    sel('Text size','fe-scale',SIZES,S.scale,v=>{S.scale=Number(v);renderBoard();}),
    h('button',{type:'button',class:'fe-toggle',onclick:checkAll},'Check all four'),
    sel('Sample','fe-scenario',[['typical','Typical'],['longest','Longest strings'],['none','No data']],S.scenario,v=>{S.scenario=v;S.cyc={};renderBoard();}),
    sel('Mirror','fe-awake',[['awake','Awake'],['asleep','Asleep']],'awake',v=>{S.awake=v==='awake';visibility();}),
    sel('Presence','fe-presence',[['present','Present'],['absent','Absent'],['unknown','Unknown']],S.sig,v=>{S.sig=v;visibility();}),
    sel('Agents','fe-overlay',[['none','None'],['toasts','3 notifications'],['main','Main card'],['stage','Full screen (Stage)']],S.overlay,v=>{S.overlay=v;els.board.dataset.overlay=v;const n=agentOverlay();els.agent.replaceWith(n);els.agent=n;visibility();}),els.play);
  els.board=h('div',{class:'fe-board',role:'application',tabindex:-1,'aria-label':'Mirror face, 1080 by 1920. Tab to a box; arrows move it, Shift moves a column, Alt resizes.'});
  els.frame=h('div',{class:'fe-frame'},els.board);els.wrap=h('div',{class:'fe-stagewrap'},els.frame,h('p',{class:'fe-caption'},'Approximate. Preview shows it on the Mirror for two minutes.'));
  els.notes=h('ul',{class:'fe-notes','aria-label':'Checks'});els.check=h('div',{class:'fe-check',hidden:true});
  els.tabs=h('div',{class:'fe-tabs',role:'tablist','aria-label':'Editor panels'});els.panel=h('div',{class:'fe-panel',role:'tabpanel',id:'fe-panel'});
  const side=h('aside',{class:'fe-side'},els.tabs,els.panel);
  els.left=h('div',{class:'fe-left'},els.wrap,els.notes,els.check);els.main=h('div',{class:'fe-main'},els.left,side);
  els.board.addEventListener('pointerdown',down);els.board.addEventListener('pointermove',move);els.board.addEventListener('pointerup',up);els.board.addEventListener('pointercancel',up);
  els.board.addEventListener('keydown',boxKey);els.board.addEventListener('dragover',e=>{if(S.dragApp){e.preventDefault();e.dataTransfer.dropEffect=S.dragApp.from?'move':'copy';}});els.board.addEventListener('drop',drop);
  document.addEventListener('keydown',e=>{if(!root.isConnected||root.closest('[hidden]')||(e.target.closest&&e.target.closest('input,select,textarea,#login')))return;const k=e.key.toLowerCase();if((e.ctrlKey||e.metaKey)&&k==='z'){e.preventDefault();e.shiftKey?redo():undo();}else if((e.ctrlKey||e.metaKey)&&k==='y'){e.preventDefault();redo();}});
}
function fitBoard(){if(!els.wrap)return;const phone=matchMedia('(max-width: 760px)').matches,w=els.wrap.clientWidth,hh=phone?innerHeight*0.7:Math.max(420,innerHeight-120);
  S.s=Math.max(0.12,Math.min(w/1080,hh/1920));vars(els.frame,{'preview-scale':S.s.toFixed(4)});}

function render(){if(!S.draft)return;clampSel();S.error=M.validate(S.draft,S.catalog);S.warn=M.warnings(S.draft,S.catalog);renderBar();renderNotes();nowShowing();
  if(S.view==='face'){renderPages();renderBoard();clearTimeout(S.sideT);S.sideT=setTimeout(renderSide,0);}else renderRules();persist();}
function renderBar(){const d=isDirty();root.dataset.dirty=String(d);
  els.state.replaceChildren(h('i',{class:'fe-dot'}),h('span',{},d?'Unsaved changes':S.isDefault?'Saved · default face':'Saved · revision '+S.revision));
  els.undo.disabled=!S.undo.length;els.redo.disabled=!S.redo.length;els.save.disabled=!d||!!S.error;els.save.title=S.error?describe(S.error):'';
  els.banner.hidden=!S.conflict;if(S.conflict)els.banner.replaceChildren(h('p',{},h('b',{},'This face was changed in another window. '),'Load theirs to discard your draft, or overwrite it with yours.'),
    h('div',{class:'fe-bar-actions'},h('button',{type:'button',class:'secondary',onclick:loadTheirs},'Load theirs'),h('button',{type:'button',class:'primary',onclick:overwrite},'Overwrite with mine')));
  previewChip();}
function renderNotes(){const items=[];if(S.error)items.push(h('li',{class:'fe-note','data-tone':'error'},h('span',{},describe(S.error)),showBtn(S.error.at)));
  for(const w of S.warn){if(w.warning==='window_overlap'){items.push(h('li',{class:'fe-note','data-tone':'warn'},h('span',{},'Page time '+(Number(/\[(\d+)\]/.exec(w.at)[1])+1)+' overlaps an earlier one; the earlier one wins.'),showBtn(w.at)));continue;}
    const p=pathOf(w.at),page=p&&S.draft.pages[p.p],c=page&&page.containers[p.i];if(!c)continue;const on=S.draft.pages.length>1?' on '+page.name:'';
    items.push(h('li',{class:'fe-note','data-tone':'warn'},h('span',{},w.warning==='keep_clear_crossed'?nameOf(c)+on+' crosses a keep-clear zone.':nameOf(c)+on+' stays hidden until a presence sensor is enabled.'),showBtn(w.at)));}
  els.notes.replaceChildren(...items);}
const showBtn=at=>pathOf(at)||pageAt(at)>=0||/^rules|^theme/.test(at||'')?h('button',{type:'button',class:'fe-link',onclick:()=>reveal(at)},'Show'):null;
const RULE_VIEW=at=>/^rules\.motion/.test(at)?'motion':'schedules';
function reveal(at){at=at||'';if(/^rules/.test(at)){S.focusAt=at;if(S.view!==RULE_VIEW(at)){location.hash='#'+RULE_VIEW(at);return;}return render();}
  const p=pathOf(at),n=pageAt(at);if(n>=0&&S.draft.pages[n])S.page=n;if(p){S.sel=p.i;S.tab='inspect';}else if(/^theme/.test(at))S.tab='theme';S.focusAt=at;
  if(S.view!=='face'){location.hash='#face';return;}render();}
function mark(focus=true){const at=S.serverAt||(S.error&&S.error.at);root.querySelectorAll('[data-at]').forEach(e=>{const a=e.dataset.at,bad=!!at&&(a===at||at.startsWith(a+'.')||a.startsWith(at+'.'));e.toggleAttribute('aria-invalid',bad);if(bad)e.setAttribute('aria-invalid','true');});
  const p=pathOf(at),here=p&&p.p===S.page;if(S.view==='face')els.board.querySelectorAll('.fe-box').forEach(b=>b.classList.toggle('invalid',!!here&&C(p.i)&&b.dataset.id===C(p.i).id));
  if(focus&&S.focusAt){const e=root.querySelector(`[data-at="${CSS.escape(S.focusAt)}"]`)||(pathOf(S.focusAt)&&root.querySelector('#fe-x'));S.focusAt=null;if(e){e.scrollIntoView({block:'nearest'});e.focus();}}}

/* Artboard */
const zi=(c,k)=>k==='slot'?50+2*c.z+(M.slotApp(c,S.catalog)==='toasts'?1:0):k==='guide'?5:10;
function renderBoard(){if(!S.draft)return;fitBoard();const t=S.draft.theme,colors=t.colors||S.catalog.presets[t.preset]||M.SCENE,b=els.board;
  vars(b,{ink:colors.ink,soft:colors.soft,accent:colors.accent,cw:t.clockWeight,ts:S.scale,'tint-c':t.tint?t.tint.color:'#000000','tint-a':t.tint?t.tint.alphaPct/100:0});
  b.dataset.overlay=S.overlay;const focused=document.activeElement&&document.activeElement.closest&&document.activeElement.closest('.fe-box');const fid=focused&&focused.dataset.id;
  const warn=new Set(S.warn.filter(w=>w.warning==='keep_clear_crossed'&&pathOf(w.at).p===S.page).map(w=>pathOf(w.at).i));
  const order=cs().map((c,i)=>i).sort((a,z)=>C(a).z-C(z).z||C(a).y-C(z).y||a-z);
  const overlays=[h('div',{class:'fe-tint'}),h('div',{class:'fe-cols'}),h('div',{class:'fe-margin'}),...M.BANDS.map(y=>vars(h('div',{class:'fe-band'},h('span',{},'y '+y)),{y})),
    h('div',{class:'fe-stagebounds'},h('span',{},'Stage bar'))];
  els.guides=h('div',{class:'fe-guides'});
  els.agent=agentOverlay();b.replaceChildren(...overlays,...order.map(i=>box(C(i),i,warn.has(i))),els.agent,els.guides);
  if(fid){const n=b.querySelector(`.fe-box[data-id="${CSS.escape(fid)}"]`);if(n)n.focus({preventScroll:true});}
  visibility(true);mark(false);} // focus moves only after the panel renders
function box(c,i,warn){const k=kind(c),slot=M.slotApp(c,S.catalog),f=k==='ordinary'?M.fit(c,S.catalog,S.scale):{shown:c.apps.map((_,j)=>j),dropped:[],overflow:false};
  const b=h('div',{class:'fe-box'+(warn?' warn':'')+(f.overflow?' overflow':''),'data-kind':k,'data-slot':slot,'data-id':c.id,'data-mode':c.mode,role:'button',tabindex:0,'aria-pressed':String(i===S.sel),
    'aria-label':nameOf(c)+', '+c.apps.map(a=>M.TITLES[a.app]||a.app).join(', ')+'. '+where(c)});
  vars(b,{x:c.x,y:c.y,w:c.w,h:c.h,zi:zi(c,k)});
  const content=h('div',{class:'fe-content','data-align':c.align});const dropped=new Set(f.dropped.map(d=>d.i));
  /* Footer ladder: draw the level the Mirror settles on (days, icons, curve, station, one tide line, lows), each ladder app at the
     height the Mirror gives it, with the Mirror's gap, bottom-aligned like the Mirror's band. */
  const ladder=k==='ordinary'&&M.ladderBox(c,S.catalog),view=ladder?M.ladderView(S.catalog,f.level):null;
  const fitted=(n,a)=>{if(view&&S.catalog.ladder.apps.includes(a.app))vars(n,{ah:M.appHeight(a,S.catalog,S.scale,c.w,f.level)});return n;};
  if(ladder){content.dataset.ladder='';content.dataset.fit=String(f.level);vars(content,{gap:S.catalog.ladder.gap[f.level]});}
  if(slot==='toasts')content.append(h('div',{class:'fe-slot-body'},'Up to '+c.apps[0].opts.max+' notifications'));
  else if(c.mode==='cycle'){const avail=avails(c,f),st=S.cyc[c.id],cur=st&&st.index!==undefined?st.index:avail.indexOf(true);vars(content,{xf:c.cycle?c.cycle.crossfadeMs+'ms':'0ms'});
    c.apps.forEach((a,j)=>content.append(h('div',{class:'fe-layer'+(j===cur?' active':''),'data-app':a.app},fitted(h('div',{class:'fe-fit','data-app':a.app},sample(a,view)),a))));}
  else c.apps.forEach((a,j)=>content.append(fitted(h('div',{class:'fe-app'+(dropped.has(j)?' dropped':''),'data-app':a.app},sample(a,view)),a)));
  const bits=[k==='ordinary'?c.id:k==='guide'?'Keep clear':M.TITLES[slot]];
  if(c.mode==='cycle'&&c.cycle)bits.push('cycles '+c.cycle.dwellS+' s');if(c.visibility.when==='presence')bits.push('on motion');
  if(f.dropped.length)bits.push(f.dropped.map(d=>M.TITLES[d.app]).join(', ')+' drop'+(f.dropped.length>1?'':'s'));
  b.append(content,h('span',{class:'fe-tag'},bits.join(' · ')),...['n','s','e','w','ne','nw','se','sw'].map(e=>h('span',{class:'fe-h','data-edge':e,'aria-hidden':'true'})));return b;}
const avails=(c,f)=>c.apps.map((a,j)=>M.hasData(a.app,S.scenario)&&!f.dropped.some(d=>d.i===j));
function sample(a,view){const s=M.SAMPLES[S.scenario],o=a.opts||{};switch(a.app){
  case 'clock':return h('div',{class:'s-clock','data-size':o.size},o.format==='24h'&&S.scenario==='longest'?'00:58':s.clock,o.format==='12h'?h('small',{},S.scenario==='longest'?'PM':'AM'):null);
  case 'greeting':return h('div',{class:'s-greet'},s.greeting);
  case 'date':return h('div',{class:'s-date'},o.style==='short'?s.date.replace(/^(\w{3})\w*, (\w{3})\w* (\d+)$/,'$1, $2 $3'):s.date);
  case 'brief':return vars(h('div',{class:'s-brief'},s.brief.length?s.brief.slice(0,o.lines).map(t=>h('p',{},t)):h('p',{class:'s-none'},'No brief yet')),{lines:o.lines});
  case 'weather-now':return s.weather?h('div',{class:'s-wx'},h('b',{},s.weather.temp),o.showDescription?h('span',{},s.weather.desc):null,o.showRange?h('small',{},s.weather.range):null):h('div',{class:'s-wx s-none'},h('b',{},'—'),h('span',{},'Conditions not live'));
  case 'forecast':{const v=view||M.ladderView(S.catalog,0);return s.forecast?h('div',{class:'s-fc'},s.forecast.slice(0,Math.min(o.days,v.days)).map(([d,hi,lo,icon])=>h('div',{},h('span',{},d),v.icons?h('i',{'aria-hidden':'true'},icon):null,h('b',{},hi),v.lows?h('small',{},lo):null))):h('div',{class:'s-none s-date'},'Forecast unavailable');}
  case 'tides':{const v=view||M.ladderView(S.catalog,0);return s.tides?h('div',{class:'s-tide','data-one-line':String(v.oneLine)},o.showCurve?curve():null,h('span',{},s.tides.label),v.station?h('small',{},s.tides.sub):null):h('div',{class:'s-none s-date'},'Tides unavailable');}
  case 'wordmark':return h('div',{class:'s-mark'},'LumenOS');default:return h('div',{});}}
const SVG='http://www.w3.org/2000/svg';
/* The Mirror's tide curve (apps/tides.js tideCurve, viewBox 0 0 200 36, stretched): one cycle, low to high to low, with the dot at the phase. */
function curve(){const s=document.createElementNS(SVG,'svg'),p=document.createElementNS(SVG,'path'),d=document.createElementNS(SVG,'circle');s.setAttribute('class','s-curve');s.setAttribute('viewBox','0 0 200 36');s.setAttribute('preserveAspectRatio','none');s.setAttribute('aria-hidden','true');
  const pt=t=>[8+184*t,18+11*Math.cos(t*Math.PI*2)];p.setAttribute('d',Array.from({length:49},(_,i)=>{const [x,y]=pt(i/48);return (i?'L':'M')+x.toFixed(1)+' '+y.toFixed(1);}).join(''));
  const [x,y]=pt(0.3);d.setAttribute('cx',x.toFixed(1));d.setAttribute('cy',y.toFixed(1));d.setAttribute('r','3.5');s.append(p,d);return s;}
function agentOverlay(){const o=h('div',{class:'fe-agent','aria-hidden':'true'}),find=n=>cs().find(c=>M.slotApp(c,S.catalog)===n);
  if(S.overlay==='toasts'){const t=find('toasts');if(t){const lane=vars(h('div',{class:'fe-toasts'}),{x:t.x,y:t.y,w:t.w,h:t.h});
    [['Hermes','Package delivered to the porch'],['Calendar','Dentist in 30 minutes'],['Home','Garage door is open']].slice(0,t.apps[0].opts.max).forEach(([a,m])=>lane.append(h('div',{class:'fe-toast'},h('b',{},a),h('span',{},m))));o.append(lane);}}
  if(S.overlay==='main'){const m=find('agent-main');if(m)o.append(vars(h('div',{class:'fe-card'},h('small',{},'Hermes'),h('b',{},'Tonight'),h('p',{},'Dinner at 7 with the Parkers. Leave by 6:35; traffic is light.')),{x:m.x,y:m.y,w:m.w}));}
  if(S.overlay==='stage')o.append(h('div',{class:'fe-stagebar'},h('b',{},M.SAMPLES[S.scenario].clock),h('span',{},M.SAMPLES[S.scenario].weather?M.SAMPLES[S.scenario].weather.temp:'—')));return o;}
/* Visibility per spec 5: fade in/out at the container's own times; yield 300 ms; sleep 700 ms. */
function visibility(initial){const fg=S.overlay==='main',stage=S.overlay==='stage',reason=S.last.awake!==S.awake?'sleep':S.last.overlay!==S.overlay?'yield':'presence';S.last={awake:S.awake,overlay:S.overlay};
  els.board.classList.toggle('asleep',!S.awake);
  els.board.querySelectorAll('.fe-box').forEach(b=>{const c=cs().find(x=>x.id===b.dataset.id);if(!c)return;const y=M.yielded(c,V(),S.catalog,fg);
    const on=M.shown(c,{awake:S.awake,quiet:false,stage,yielded:y,sig:S.sig}),content=b.querySelector('.fe-content');
    if(!initial&&S.vis[c.id]!==on)vars(content,{fade:(reason==='sleep'?700:reason==='yield'||y?300:M.fadeMs(c.visibility,on))+'ms'});else if(initial)vars(content,{fade:'0ms'});
    content.classList.toggle('off',!on);b.dataset.hiddenNow=String(!on);S.vis[c.id]=on;});}
function tick(){if(!S||!S.draft)return;previewChip();if(!S.play)return;const now=performance.now(),fg=S.overlay==='main';
  els.board.querySelectorAll('.fe-box[data-mode="cycle"]').forEach(b=>{const c=cs().find(x=>x.id===b.dataset.id);if(!c||!c.cycle||kind(c)!=='ordinary')return;
    const f=M.fit(c,S.catalog,S.scale),paused=!S.awake||S.overlay==='stage'||M.yielded(c,V(),S.catalog,fg),prev=S.cyc[c.id],st=M.cycleStep(prev,now,avails(c,f),paused,c.cycle.dwellS*1000);S.cyc[c.id]=st;
    if(!prev||prev.index!==st.index)b.querySelectorAll('.fe-layer').forEach((l,j)=>l.classList.toggle('active',j===st.index));});}

/* Pointer: drag moves, handles resize; snap unless Alt; ordinary boxes never overlap. */
const point=e=>({x:e.clientX/S.s,y:e.clientY/S.s});
function mins(c){const k=kind(c),r=M.SLOT_RECT[M.slotApp(c,S.catalog)];if(r)return {w:r.w[0],h:r.h[0],W:r.w[1],H:r.h[1]};if(k==='guide')return {w:M.LIMITS.minW,h:M.LIMITS.minH,W:960,H:1800};
  const need=c.mode==='cycle'?Math.max(...c.apps.map(a=>M.minH(a,S.catalog,1.5))):(a=>a?M.minH(a,S.catalog,1.5):0)(c.apps.find(a=>!(cat(a.app).dropAtScale!==null&&cat(a.app).dropAtScale<=1.5)));
  return {w:Math.max(M.LIMITS.minW,...c.apps.map(a=>M.minW(a,S.catalog))),h:Math.max(M.LIMITS.minH,need),W:960,H:1800};}
function bound(c,r){const m=mins(c);return M.clampRect({...r,w:Math.min(r.w,m.W),h:Math.min(r.h,m.H)},m);}
const blocked=(i,r)=>M.overlapping(V(),S.catalog,i,r);
/* Slide from `from` toward `to`, axis by axis, stopping where the box would touch another ordinary box. */
function slide(i,from,to){let r={...from};for(const ax of ['x','y']){const d=Math.sign(to[ax]-r[ax]);while(r[ax]!==to[ax]){const n={...r,[ax]:r[ax]+d};if(blocked(i,n).length)break;r=n;}}return r;}
/* System slots paint above the boxes, so a pointer on an unselected slot goes to the box under it, if any; a selected slot keeps the pointer so it can be dragged across boxes. */
function hit(e){const b=e.target.closest('.fe-box');if(!b||b.dataset.kind!=='slot'||b.getAttribute('aria-pressed')==='true')return b;
  return document.elementsFromPoint(e.clientX,e.clientY).map(n=>n.closest&&n.closest('.fe-box')).find(x=>x&&x.dataset.kind!=='slot')||b;}
function down(e){if(e.button>0)return;const b=hit(e);if(!b){if(e.target.closest('.fe-board')){select(-1);}return;}
  const i=cs().findIndex(c=>c.id===b.dataset.id),c=C(i);if(i!==S.sel)select(i,false);
  S.drag={i,el:b,edge:b.contains(e.target)&&e.target.dataset.edge||'',p:point(e),rect:{x:c.x,y:c.y,w:c.w,h:c.h},last:{x:c.x,y:c.y,w:c.w,h:c.h},moved:false};b.setPointerCapture(e.pointerId);e.preventDefault();b.focus({preventScroll:true});}
function move(e){const d=S.drag;if(!d)return;const p=point(e),dx=p.x-d.p.x,dy=p.y-d.p.y;if(!d.moved&&Math.abs(dx)+Math.abs(dy)<3/S.s)return;d.moved=true;
  const c=C(d.i),r0=d.rect,t=M.snapTargets(V(),d.i);let cand,guides={x:[],y:[]};
  if(!d.edge){cand={...r0,x:Math.round(r0.x+dx),y:Math.round(r0.y+dy)};if(!e.altKey)({rect:cand,guides}=M.snapMove(cand,t));cand=bound(c,cand);}
  else{const E=d.edge;cand={...r0};if(E.includes('e'))cand.w=Math.round(r0.w+dx);if(E.includes('s'))cand.h=Math.round(r0.h+dy);if(E.includes('w')){cand.x=Math.round(r0.x+dx);cand.w=r0.w-(cand.x-r0.x);}if(E.includes('n')){cand.y=Math.round(r0.y+dy);cand.h=r0.h-(cand.y-r0.y);}
    if(!e.altKey)({rect:cand,guides}=M.snapResize(cand,E,t));const m=mins(c);
    if(E.includes('w')){const right=r0.x+r0.w;cand.w=Math.max(m.w,Math.min(m.W,right-Math.max(60,cand.x)));cand.x=right-cand.w;}else cand.w=Math.max(m.w,Math.min(m.W,cand.w,1020-cand.x));
    if(E.includes('n')){const bottom=r0.y+r0.h;cand.h=Math.max(m.h,Math.min(m.H,bottom-Math.max(60,cand.y)));cand.y=bottom-cand.h;}else cand.h=Math.max(m.h,Math.min(m.H,cand.h,1860-cand.y));}
  const hit=blocked(d.i,cand);d.el.classList.toggle('blocked',hit.length>0);
  if(hit.length){cand=d.edge?d.last:slide(d.i,d.last,cand);if(!d.warned){d.warned=true;ctx.status('Boxes can’t overlap: '+hit.join(', ')+' is in the way.');}}
  d.last=cand;Object.assign(c,cand);vars(d.el,{x:c.x,y:c.y,w:c.w,h:c.h});drawGuides(hit.length?{x:[],y:[]}:guides);}
function up(){const d=S.drag;if(!d)return;S.drag=null;d.el.classList.remove('blocked');drawGuides({x:[],y:[]});if(d.moved)commit(where(C(d.i)));}
function drawGuides(g){if(!els.guides)return;els.guides.replaceChildren(...g.x.map(x=>vars(h('i',{class:'gx'}),{x})),...g.y.map(y=>vars(h('i',{class:'gy'}),{y})));}
function select(i,full=true){S.sel=i;if(i>=0&&S.tab!=='inspect'&&S.tab!=='apps')S.tab='inspect';els.board.querySelectorAll('.fe-box').forEach(b=>b.setAttribute('aria-pressed',String(i>=0&&b.dataset.id===C(i).id)));
  if(i>=0)announce(where(C(i)));if(full)renderSide();else{clearTimeout(S.sideT);S.sideT=setTimeout(renderSide,0);}}
function boxKey(e){const b=e.target.closest('.fe-box');if(!b)return;const i=cs().findIndex(c=>c.id===b.dataset.id),c=C(i);
  if(e.key==='Escape'){select(-1);return;}if(e.key==='Enter'||e.key===' '){e.preventDefault();select(i);S.tab='inspect';S.focusAt=PA()+'containers['+i+'].x';renderSide();return;}
  if(e.key==='Delete'||e.key==='Backspace'){e.preventDefault();remove(i);return;}
  const dir={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];if(!dir)return;e.preventDefault();if(i!==S.sel)select(i,false);
  const step=e.shiftKey?M.COLUMN:M.RHYTHM,r0={x:c.x,y:c.y,w:c.w,h:c.h};const m=mins(c);let r=e.altKey?{...r0,w:Math.max(m.w,Math.min(m.W,r0.w+dir[0]*step)),h:Math.max(m.h,Math.min(m.H,r0.h+dir[1]*step))}:bound(c,{...r0,x:r0.x+dir[0]*step,y:r0.y+dir[1]*step});
  if(r.x+r.w>1020||r.y+r.h>1860){ctx.status('That would cross the safe margin.','error');return;}const hit=blocked(i,r);if(hit.length){ctx.status('Boxes can’t overlap: '+hit.join(', ')+' is in the way.','error');return;}
  Object.assign(c,r);commit(where(c));}
function remove(i){const c=C(i),k=kind(c);if(k==='slot'){ctx.status('The '+M.TITLES[M.slotApp(c,S.catalog)].toLowerCase()+' is a system slot. Move or resize it instead.','error');return;}
  cs().splice(i,1);S.sel=-1;ctx.status('Removed '+nameOf(c)+'. Undo brings it back.');commit('Removed '+c.id);}

/* Palette: click adds to the selected box or places a new one; drag drops onto a box or empty glass. */
function canAdd(app){const c=cat(app);if(c.slot)return {ok:false,why:'System slot · always on the face'};if(c.role!=='guide'&&M.placed(V()).has(app)){const box=cs().find(x=>x.apps.some(a=>a.app===app));return {ok:false,placed:true,why:'Placed in '+nameOf(box)+' · drag to move'};}
  if(M.placements(V())>=M.LIMITS.placements)return {ok:false,why:'24 apps is the most a page holds'};if(appsAll()>=M.LIMITS2.placements)return {ok:false,why:'90 apps is the most all pages hold'};return {ok:true};}
function addApp(app,at,target){const ok=canAdd(app);if(!ok.ok){ctx.status(ok.why,'error');return;}const guide=cat(app).role==='guide';
  if(target!==undefined&&target>=0&&!guide&&kind(C(target))==='ordinary'){const c=C(target);if(c.apps.length>=M.LIMITS.apps)return ctx.status('A box holds at most six apps.','error');
    c.apps.push({app,opts:{...M.OPT_DEFAULTS[app]}});S.sel=target;grow(target);ctx.status('Added '+M.TITLES[app]+' to '+c.id+'.');return commit('Added '+M.TITLES[app]+' to '+c.id);}
  if(cs().length>=M.LIMITS.containers||boxesAll()>=M.LIMITS2.containers)return ctx.status(cs().length>=M.LIMITS.containers?'A page holds at most 12 boxes.':'All pages together hold at most 60 boxes.','error');
  const c=M.newContainer(V(),S.catalog,app,at||{x:540,y:960});if(!c)return ctx.status('No free space for a new box. Make room first.','error');
  cs().push(c);S.sel=cs().length-1;ctx.status('Placed '+M.TITLES[app]+' in a new box, '+c.id+'.');commit('Placed '+where(c));}
function drop(e){const d=S.dragApp;S.dragApp=null;if(!d)return;e.preventDefault();const r=els.board.getBoundingClientRect(),p={x:(e.clientX-r.left)/S.s,y:(e.clientY-r.top)/S.s};
  const b=hit(e),to=b?cs().findIndex(c=>c.id===b.dataset.id):-1;if(d.from)moveApp(d.from,to,p);else addApp(d.app,p,to);}
/* A box that gained an app grows downward (then upward) to the height its apps need at the largest text size, if the glass has room;
   otherwise it stays and the too-small check says so. */
function grow(i){const c=C(i);if(!c||kind(c)!=='ordinary')return;const m=mins(c),w=Math.max(c.w,m.w),hh=Math.max(c.h,m.h);if(w===c.w&&hh===c.h)return;
  for(const y of [c.y,Math.max(60,c.y+c.h-hh)])for(const x of [c.x,Math.max(60,Math.min(c.x,1020-w)),Math.max(60,c.x+c.w-w)]){const r={x,y,w,h:hh};
    if(r.x+r.w<=1020&&r.y+r.h<=1860&&!blocked(i,r).length){Object.assign(c,r);return;}}}
/* A placed app moves: onto another box (joins its end), or onto empty glass (a new box). A box it leaves empty goes. */
function moveApp(from,to,at){const c=C(from.i),a=c&&c.apps[from.j];if(!a)return;const title=M.TITLES[a.app]||a.app;
  if(to===from.i)return;if(to>=0&&kind(C(to))!=='ordinary'){if(!at)return ctx.status(title+' can’t go into a system slot or keep-clear zone.','error');to=-1;} // slots and guides overlay the glass
  if(to>=0){const t=C(to);
    if(t.apps.length>=M.LIMITS.apps)return ctx.status('A box holds at most six apps.','error');const id=t.id;M.moveApp(V(),S.catalog,from.i,from.j,to,t.apps.length);
    S.sel=cs().findIndex(x=>x.id===id);grow(S.sel);ctx.status('Moved '+title+' to '+id+'.');return commit('Moved '+title+' to '+id);}
  if(c.apps.length>1&&(cs().length>=M.LIMITS.containers||boxesAll()>=M.LIMITS2.containers))return ctx.status('No room for another box.','error');
  const n=M.moveToNew(V(),S.catalog,from.i,from.j,at||{x:540,y:960});if(!n)return ctx.status('No free space for a new box there. Make room first.','error');
  S.sel=cs().indexOf(n);ctx.status('Moved '+title+' to a new box, '+n.id+'.');commit('Moved '+title+' to '+where(n));}

/* Side panel */
const TABS=[['inspect','Box'],['apps','Widgets'],['theme','Theme'],['history','History']];
function renderSide(){if(!S.draft)return;const active=document.activeElement,fid=active&&root.contains(active)&&els.panel.contains(active)?active.id:null;
  els.tabs.replaceChildren(...TABS.map(([k,t])=>h('button',{type:'button',role:'tab',id:'fe-tab-'+k,'aria-selected':String(S.tab===k),'aria-controls':'fe-panel',tabindex:S.tab===k?0:-1,onclick:()=>{S.tab=k;renderSide();},
    onkeydown:e=>{const n=TABS.findIndex(x=>x[0]===k)+({ArrowRight:1,ArrowLeft:-1}[e.key]||0);if(n!==TABS.findIndex(x=>x[0]===k)&&TABS[(n+4)%4]){S.tab=TABS[(n+4)%4][0];renderSide();root.querySelector('#fe-tab-'+S.tab).focus();}}},t)));
  els.panel.setAttribute('aria-labelledby','fe-tab-'+S.tab);
  swap(els.panel,()=>({inspect:inspector,apps:palette,theme:theme,history:history}[S.tab])().flat().filter(Boolean));
  if(fid){const n=root.querySelector('#'+CSS.escape(fid));if(n)n.focus({preventScroll:true});}mark();}
const num=(id,label,at,val,min,max,step,fn,suffix)=>h('label',{class:'fe-field',for:id},h('span',{},label),h('span',{class:'fe-num'},h('input',{id,type:'number',inputmode:'decimal',min,max,step,value:String(val),'data-at':at,
  onchange:e=>fn(e.target.value),onkeydown:e=>{if(e.key==='Enter'){e.preventDefault();fn(e.target.value);}}}),suffix?h('small',{},suffix):null));
const pick=(id,label,at,val,opts,fn,dis)=>h('label',{class:'fe-field',for:id},h('span',{},label),h('select',{id,'data-at':at,disabled:dis,onchange:e=>fn(e.target.value),value:String(val)},opts.map(([v,t])=>h('option',{value:String(v)},t))));
const secs=v=>Math.round(Number(v)*10)*100,ints=v=>Math.round(Number(v));
function inspector(){const i=S.sel,c=C(i);
  if(!c)return [h('p',{class:'fe-help'},'Select a box on the face to edit it. Tab moves between boxes; arrows nudge 8 px, Shift+arrows a column, Alt+arrows resize; Delete removes; Ctrl+Z undoes.'),
    h('ul',{class:'fe-list'},cs().map((x,j)=>h('li',{},h('button',{type:'button',class:'fe-row',onclick:()=>{select(j);const b=els.board.querySelector(`.fe-box[data-id="${CSS.escape(x.id)}"]`);if(b)b.focus();}},h('b',{},nameOf(x)),h('small',{},kind(x)==='slot'?'System slot':kind(x)==='guide'?'Guide':x.apps.map(a=>M.TITLES[a.app]).join(', '))))))];
  const k=kind(c),A=PA()+`containers[${i}]`,set=(f,v)=>{f(v);commit(where(c));},ord=k==='ordinary';
  const geo=(f,lo,hi)=>num('fe-'+f,f,A+'.'+f,c[f],lo,hi,1,v=>{const n=ints(v);if(!Number.isFinite(n))return render();const r={x:c.x,y:c.y,w:c.w,h:c.h,[f]:n},hit=blocked(i,r);
    if(hit.length){ctx.status('Boxes can’t overlap: '+hit.join(', ')+' is in the way.','error');return render();}c[f]=n;commit(where(c));});
  const out=[h('div',{class:'fe-head'},S.savedIds.has(pg().id+'/'+c.id)||!ord?h('h3',{},nameOf(c)):h('label',{class:'fe-field fe-id',for:'fe-id'},h('span',{},'Name'),h('input',{id:'fe-id',value:c.id,maxlength:24,'data-at':A+'.id',spellcheck:'false',
      onchange:e=>{const v=e.target.value.trim();if(!/^[a-z][a-z0-9-]{0,23}$/.test(v)||cs().some((x,j)=>j!==i&&x.id===v)){ctx.status('Names are lowercase letters, digits and dashes, start with a letter and are unique.','error');return render();}c.id=v;commit('Renamed to '+v);}})),
    h('span',{class:'fe-chip','data-kind':k},k==='slot'?'System slot':k==='guide'?'Guide':'Box')),
    k==='slot'?h('p',{class:'fe-help'},M.slotApp(c,S.catalog)==='toasts'?'Notifications from agents land here, above everything else. Width 480 to 960, height 120 to 480.':'Agents’ cards land here, above the face. Boxes under it fade while a card shows. At least 600 by 480.'):null,
    k==='guide'?h('p',{class:'fe-help'},'Draws nothing on the glass. Boxes that cross it get a yellow note, never a refusal.'):null,
    h('fieldset',{class:'fe-grid4'},h('legend',{},'Position and size (canvas px)'),geo('x',60,900),geo('y',60,1804),geo('w',120,960),geo('h',56,1800))];
  if(k==='slot')out.push(h('div',{class:'fe-field'},h('span',{},'Layer'),h('span',{class:'fe-z'},h('button',{type:'button',class:'secondary',disabled:c.z<=0,'aria-label':'Send back',onclick:()=>set(v=>c.z=v,c.z-1)},'Back'),h('output',{'data-at':A+'.z'},String(c.z)),h('button',{type:'button',class:'secondary',disabled:c.z>=20,'aria-label':'Bring forward',onclick:()=>set(v=>c.z=v,c.z+1)},'Forward')),
    h('small',{class:'fe-help'},'Both system slots paint above every box; the higher layer paints above the other slot. Notifications win a tie.')));
  if(ord){out.push(pick('fe-align','Align',A+'.align',c.align,[['start','Start'],['center','Center'],['end','End']],v=>set(x=>c.align=x,v)));
    out.push(h('fieldset',{class:'fe-set'},h('legend',{},'Apps in this box'),
      pick('fe-mode','Show',A+'.mode',c.mode,[['stack','All, top to bottom'],['cycle','One at a time (cycle)']],v=>set(x=>{c.mode=x;c.cycle=x==='cycle'?(c.cycle||{dwellS:8,crossfadeMs:400}):null;},v)),
      c.mode==='cycle'&&c.cycle?h('div',{class:'fe-row2'},num('fe-dwell','Each app for',A+'.cycle.dwellS',c.cycle.dwellS,3,600,1,v=>set(x=>c.cycle.dwellS=x,ints(v)),'s'),
        num('fe-xfade','Crossfade',A+'.cycle.crossfadeMs',c.cycle.crossfadeMs/1000,0,2,0.1,v=>set(x=>c.cycle.crossfadeMs=x,secs(v)),'s')):null,
      h('ol',{class:'fe-apps','data-at':A+'.apps'},c.apps.map((a,j)=>appRow(c,i,a,j)))));
    const v=c.visibility,VA=A+'.visibility';
    out.push(h('fieldset',{class:'fe-set'},h('legend',{},'Visibility'),pick('fe-when','Show',VA+'.when',v.when,[['always','Always'],['presence','When someone is in front']],x=>set(y=>v.when=y,x)),
      v.when==='presence'?[h('div',{class:'fe-row2'},num('fe-fadein','Fade in',VA+'.fadeInMs',v.fadeInMs/1000,0,10,0.1,x=>set(y=>v.fadeInMs=y,secs(x)),'s'),num('fe-fadeout','Fade out',VA+'.fadeOutMs',v.fadeOutMs/1000,0,10,0.1,x=>set(y=>v.fadeOutMs=y,secs(x)),'s')),
        h('div',{class:'fe-row2'},num('fe-hold','Stay after motion',VA+'.holdS',v.holdS,5,3600,1,x=>set(y=>v.holdS=y,ints(x)),'s'),pick('fe-unknown','If presence is unknown',VA+'.onUnknown',v.onUnknown,[['show','Show'],['hide','Hide']],x=>set(y=>v.onUnknown=y,x))),
        h('p',{class:'fe-help'},'Motion reaches the Mirror about 4 to 5 seconds after it happens.'),v.onUnknown==='hide'?h('p',{class:'fe-help','data-tone':'warn'},'Hidden until a presence sensor is enabled.'):null]:null));}
  out.push(h('div',{class:'actions'},h('button',{type:'button',class:'danger',disabled:k==='slot',title:k==='slot'?'System slots can be moved but not removed':'',onclick:()=>remove(i)},k==='slot'?'System slot · can’t remove':'Remove box')));return out;}
function appRow(c,i,a,j){const spec=M.OPTS[a.app]||{},AT=PA()+`containers[${i}].apps[${j}]`,set=f=>{f();commit(where(c));};
  const opts=Object.entries(spec).map(([k,s])=>{const id=`fe-o-${j}-${k}`,at=AT+'.opts.'+k;
    if(s.b)return h('label',{class:'fe-tick',for:id},h('input',{id,type:'checkbox',checked:!!a.opts[k],'data-at':at,onchange:e=>set(()=>a.opts[k]=e.target.checked)}),h('span',{},M.OPT_LABELS[k]||k));
    if(s.e)return pick(id,M.OPT_LABELS[k]||k,at,a.opts[k],s.e.map(v=>[v,M.OPT_LABELS[v]||v]),v=>set(()=>a.opts[k]=v));
    return num(id,M.OPT_LABELS[k]||k,at,a.opts[k],s.i[0],s.i[1],1,v=>set(()=>a.opts[k]=Math.max(s.i[0],Math.min(s.i[1],ints(v)))));});
  const mv=d=>()=>{if(!M.reorderApp(c,j,d))return;S.focusAt=PA()+`containers[${i}].apps[${j+d}].app`;commit(M.TITLES[a.app]+' moved to position '+(j+d+1));};
  const others=cs().map((x,k)=>[x,k]).filter(([x,k])=>k!==i&&kind(x)==='ordinary');
  const li=h('li',{'data-at':AT+'.app',tabindex:0,draggable:true,class:'fe-app-row','aria-label':(M.TITLES[a.app]||a.app)+', position '+(j+1)+' of '+c.apps.length+'. Alt+Up or Alt+Down reorders; drag onto the face to move.',
    onkeydown:e=>{if(!e.altKey||!['ArrowUp','ArrowDown'].includes(e.key))return;e.preventDefault();mv(e.key==='ArrowUp'?-1:1)();},
    ondragstart:e=>{if(e.target!==li)return;S.dragApp={app:a.app,from:{i,j}};e.dataTransfer.setData('text/plain',a.app);e.dataTransfer.effectAllowed='move';li.classList.add('dragging');},
    ondragend:()=>{S.dragApp=null;li.classList.remove('dragging');},
    ondragover:e=>{const d=S.dragApp;if(d&&d.from&&d.from.i===i){e.preventDefault();e.dataTransfer.dropEffect='move';}},
    ondrop:e=>{const d=S.dragApp;if(!d||!d.from||d.from.i!==i)return;e.preventDefault();e.stopPropagation();S.dragApp=null;const from=d.from.j;if(from===j)return;
      const [x]=c.apps.splice(from,1);c.apps.splice(j,0,x);S.focusAt=PA()+`containers[${i}].apps[${j}].app`;commit(M.TITLES[x.app]+' moved to position '+(j+1));}});
  const moveTo=h('label',{class:'fe-field',for:`fe-move-${j}`},h('span',{},'Move to'),h('select',{id:`fe-move-${j}`,onchange:e=>{const v=e.target.value;if(v==='')return;moveApp({i,j},v==='new'?-1:Number(v),null);}},
    h('option',{value:''},'Keep in '+c.id),others.map(([x,k])=>h('option',{value:String(k),disabled:x.apps.length>=M.LIMITS.apps},x.id)),h('option',{value:'new'},'A new box')));
  li.append(h('div',{class:'fe-app-head'},h('b',{},M.TITLES[a.app]||a.app),h('span',{class:'fe-app-tools'},
    h('button',{type:'button',class:'ghost','aria-label':'Move '+M.TITLES[a.app]+' up',disabled:j===0,onclick:mv(-1)},'↑'),h('button',{type:'button',class:'ghost','aria-label':'Move '+M.TITLES[a.app]+' down',disabled:j===c.apps.length-1,onclick:mv(1)},'↓'),
    h('button',{type:'button',class:'ghost','aria-label':'Remove '+M.TITLES[a.app],disabled:c.apps.length<2,onclick:()=>set(()=>{c.apps.splice(j,1);if(c.mode==='cycle'&&c.apps.length<2){c.mode='stack';c.cycle=null;}})},'Remove'))),
    opts.length?h('div',{class:'fe-opts'},opts):null,moveTo);return li;}
function palette(){const target=S.sel>=0&&kind(C(S.sel))==='ordinary'?S.sel:-1;
  return [h('p',{class:'fe-help'},(target>=0?`Click to add to ${C(target).id}, or drag onto the face.`:'Click to place in a new box, or drag onto the face.')+' Each app is placed once a page; drag a placed one to move it.'),
    h('ul',{class:'fe-palette'},Object.keys(S.catalog.apps).map(app=>{const ok=canAdd(app),guide=cat(app).role==='guide',slot=cat(app).slot,where=()=>{const i=cs().findIndex(c=>c.apps.some(a=>a.app===app));return {i,j:i<0?-1:C(i).apps.findIndex(a=>a.app===app)};};
      return h('li',{},h('button',{type:'button',class:'fe-pal','data-app':app,'data-placed':ok.placed?'true':null,draggable:ok.ok||!!ok.placed,'aria-disabled':String(!ok.ok&&!slot&&!ok.placed),
        ondragstart:e=>{S.dragApp=ok.placed?{app,from:where()}:{app};e.dataTransfer.setData('text/plain',app);e.dataTransfer.effectAllowed=ok.placed?'move':'copy';},ondragend:()=>{S.dragApp=null;},
        onclick:()=>{if(slot||ok.placed){const j=slot?cs().findIndex(c=>M.slotApp(c,S.catalog)===app):where().i;select(j);S.tab='inspect';renderSide();return;}addApp(app,null,guide?-1:target);}},
        h('b',{},M.TITLES[app]||app),h('small',{},ok.ok?M.BLURBS[app]:slot?M.BLURBS[app]+' Select to move it.':ok.why)));}))];}
function theme(){const t=S.draft.theme,cols=t.colors||S.catalog.presets[t.preset]||M.SCENE,set=f=>{f();commit('Theme changed');};
  const sw=p=>{const c=p==='custom'?(t.colors||cols):p==='scene'?M.SCENE:S.catalog.presets[p];return h('button',{type:'button',role:'radio',class:'fe-swatch','aria-checked':String(t.preset===p),'data-at':'theme.preset',
    onclick:()=>set(()=>{t.preset=p;t.colors=p==='custom'?{...cols}:null;})},h('span',{class:'fe-dots'},['ink','soft','accent'].map(k=>vars(h('i',{}),{c:c[k]}))),h('span',{},p==='scene'?'Scene':p[0].toUpperCase()+p.slice(1)));};
  const colour=k=>{const L=M.luminance(cols[k]),ok=L>=M.CONTRAST_FLOOR[k],need=k==='ink'?'7:1':'4.5:1';
    return h('div',{class:'fe-colour'},h('label',{for:'fe-c-'+k},{ink:'Text',soft:'Secondary text',accent:'Accent'}[k]),h('input',{id:'fe-c-'+k,type:'color',value:cols[k],'data-at':'theme.colors.'+k,
      onchange:e=>set(()=>{t.colors={...cols,[k]:e.target.value.toLowerCase()};t.preset='custom';})}),h('span',{class:'fe-badge','data-ok':String(ok)},M.contrast(cols[k]).toFixed(1)+':1 · '+(ok?'Pass':'Needs '+need)));};
  const safe=M.tintSafe(t.tint);
  return [h('fieldset',{class:'fe-set'},h('legend',{},'Scheme'),h('div',{class:'fe-swatches',role:'radiogroup','aria-label':'Scheme'},M.PRESETS.map(sw)),
      h('p',{class:'fe-help'},t.preset==='scene'?'Scene follows day, sunset and night, as today.':'Editing a colour switches to Custom.')),
    h('fieldset',{class:'fe-set'},h('legend',{},'Colours on black'),['ink','soft','accent'].map(colour)),
    h('div',{class:'fe-row2'},pick('fe-font','Font','theme.font',t.font,[['manrope','Manrope']],()=>{},true),pick('fe-weight','Clock weight','theme.clockWeight',t.clockWeight,M.WEIGHTS.map(w=>[w,String(w)]),v=>set(()=>t.clockWeight=Number(v)))),
    h('p',{class:'fe-help'},'More fonts need bundling on the Mirror first.'),
    h('fieldset',{class:'fe-set'},h('legend',{},'Background tint'),h('label',{class:'fe-tick',for:'fe-tint-on'},h('input',{id:'fe-tint-on',type:'checkbox',checked:!!t.tint,'data-at':'theme.tint',onchange:e=>set(()=>t.tint=e.target.checked?{color:'#1a1208',alphaPct:4}:null)}),h('span',{},'Tint the glass faintly')),
      t.tint?h('div',{class:'fe-row2'},h('div',{class:'fe-colour'},h('label',{for:'fe-tint-c'},'Tint colour'),h('input',{id:'fe-tint-c',type:'color',value:t.tint.color,'data-at':'theme.tint.color',onchange:e=>set(()=>t.tint.color=e.target.value.toLowerCase())})),
        num('fe-tint-a','Strength','theme.tint.alphaPct',t.tint.alphaPct,1,8,1,v=>set(()=>t.tint.alphaPct=Math.max(1,Math.min(8,ints(v)))),'%')):null,
      t.tint?h('span',{class:'fe-badge','data-ok':String(safe)},safe?'Mirror-safe':'Too bright: the glass would glow'):null)];}
function history(){const when=ts=>new Date(ts*1000).toLocaleString([],{dateStyle:'medium',timeStyle:'short'}),d=isDirty();
  return [h('p',{class:'fe-help'},'The Mirror keeps the last ten saved faces.'),
    h('ul',{class:'fe-list'},S.history.length?[...S.history].sort((a,b)=>b.revision-a.revision).map(r=>h('li',{class:'fe-hist'},h('span',{},h('b',{},'Revision '+r.revision),h('small',{},when(r.ts))),
      r.revision===S.revision?h('span',{class:'fe-chip'},'Current'):confirmBtn('revert-'+r.revision,'Revert to this','Confirm revert',()=>post('/owner/face/revert',{revision:S.revision,to:r.revision},'Reverted to revision '+r.revision+'.')))):h('li',{class:'fe-empty'},'Nothing saved yet. The Mirror shows the default face.')),
    h('div',{class:'actions'},h('button',{type:'button',class:'secondary',disabled:!d,onclick:()=>{S.draft=M.clone(S.saved);S.sel=-1;clampSel();commit('Reverted to saved');ctx.status('Back to the saved face. Undo restores your draft.');}},'Revert to saved'),
      confirmBtn('reset','Reset to default','Confirm reset',()=>post('/owner/face/reset',{revision:S.revision},'The Mirror is back to the default face.')))];}
const rerender=()=>{if(S.view==='face'){renderPages();renderSide();}else renderRules();};
function confirmBtn(key,label,sure,fn){const armed=S.confirm===key;return h('button',{type:'button',class:armed?'danger':'secondary','data-confirm':key,onclick:()=>{if(!armed){S.confirm=key;clearTimeout(S.confirmT);S.confirmT=setTimeout(()=>{S.confirm=null;rerender();},5000);rerender();const b=root.querySelector(`[data-confirm="${CSS.escape(key)}"]`);if(b)b.focus();return;}S.confirm=null;fn();}},armed?sure:label);}

/* Server: save with revision conflicts, 401 keeps the draft and retries after sign-in. */
async function run(fn){try{return await fn();}catch(e){
  if(e.status===401){S.pending=()=>run(fn);persist();ctx.signin('Your session ended. Sign in again; your face draft is kept.');return;}
  if(e.code==='face_revision_changed'){S.conflict=true;renderBar();ctx.status(ERR.face_revision_changed,'error');return;}
  if(e.at!==undefined&&e.at!==null){S.serverAt=e.at;reveal(e.at);ctx.status(describe({error:e.code,at:e.at}),'error');return;}ctx.status(ERR[e.code]||e.message,'error');}}
function save(revision){if(S.error){ctx.status(describe(S.error),'error');return;}els.save.disabled=true;
  return run(async()=>{const body={revision:revision??S.base,face:S.draft};const r=await ctx.api('/owner/face','PUT',body);S.conflict=false;S.revision=S.base=r.revision;sessionStorage.removeItem(KEY);await refresh(true);ctx.status('Saved. The Mirror shows it within a few seconds.');}).finally(renderBar);}
function loadTheirs(){return run(async()=>{const v=await ctx.api('/owner/face');S.conflict=false;S.revision=S.base=v.revision;S.draft=M.normalize(v.face);S.sel=-1;clampSel();commit('Loaded the saved face');await refresh(true);ctx.status('Loaded the face saved in the other window. Undo brings your draft back.');});}
function overwrite(){return run(async()=>{const v=await ctx.api('/owner/face');S.conflict=false;await save(v.revision);});}
function post(path,body,done){return run(async()=>{await ctx.api(path,'POST',body);S.conflict=false;sessionStorage.removeItem(KEY);const before=S.draft;await refresh();if(json(before)!==json(S.draft)){S.undo.push(json(before));S.mark=json(S.draft);}S.sel=-1;render();ctx.status(done);});}
function showOnMirror(){if(S.error){ctx.status(describe(S.error),'error');return;}
  const page=S.view==='face'?pg():S.draft.pages[0];
  return run(async()=>{const r=await ctx.api('/owner/face/preview','POST',{face:S.draft,page:page.id});S.previewUntil=Date.now()+(r.expiresInS||120)*1000;S.previewName=page.name;previewChip();
    ctx.status('Showing '+page.name+' on the Mirror for two minutes. Schedules and motion are paused while it shows.');});}
function previewChip(){if(!els.preview)return;const left=Math.ceil((S.previewUntil-Date.now())/1000);if(left<=0){if(!els.preview.hidden)els.preview.hidden=true;return;}
  const t=Math.floor(left/60)+':'+String(left%60).padStart(2,'0');if(els.preview.hidden||!els.previewTime){els.previewTime=h('b',{class:'fe-count'});
    els.preview.replaceChildren(h('i',{class:'fe-dot'}),h('span',{},S.previewName?'Your draft of '+S.previewName+' is on the Mirror ':'Your draft is on the Mirror '),els.previewTime,h('button',{type:'button',class:'secondary',onclick:()=>run(async()=>{await ctx.api('/owner/face/preview/clear','POST',{});S.previewUntil=0;previewChip();ctx.status('The Mirror is back to the saved face.');})},'Clear'));els.preview.hidden=false;}
  els.previewTime.textContent=t;}
function checkAll(){const rows=M.SCALES.map(sc=>{const items=cs().filter(c=>kind(c)==='ordinary').map(c=>({c,f:M.fit(c,S.catalog,sc)})).filter(x=>x.f.dropped.length||x.f.overflow);
    return h('li',{},h('b',{},SIZES.find(s=>s[0]===sc)[1]+' ('+sc+')'),items.length?h('span',{},items.map(({c,f})=>c.id+': '+[f.dropped.length?f.dropped.map(d=>M.TITLES[d.app]).join(', ')+(f.dropped.length>1?' drop':' drops'):'',f.overflow?'overflows':''].filter(Boolean).join(', ')).join(' · ')):h('span',{},'Everything fits'));});
  els.check.replaceChildren(h('div',{class:'fe-check-head'},h('b',{},'All four text sizes'),h('button',{type:'button',class:'ghost',onclick:()=>{els.check.hidden=true;}},'Close')),h('ul',{},rows));els.check.hidden=false;}

/* Pages: Home | … | + Add page. Ids are stable; renaming changes only the name. Home stays first and can't be deleted. */
const ruleBadge=(p,i)=>{const r=S.draft.rules,ws=r.windows.filter(w=>w.page===p.id),bits=[];
  if(ws.length)bits.push(['i-clock',M.rangeText(ws[0])+(ws.length>1?' +'+(ws.length-1):'')]);if(r.motion.page===p.id)bits.push(['i-motion','On motion']);
  if(i===0&&r.sleep.enabled)bits.push(['i-clock','Sleeps '+M.clockText(r.sleep.start)+'–'+M.clockText(r.sleep.end)]);return bits;};
function setPage(i){if(i===S.page||!S.draft.pages[i])return;S.page=i;S.sel=-1;S.cyc={};S.vis={};S.addMenu=false;announce('Editing '+pg().name);render();
  const t=root.querySelector('#fe-page-'+i);if(t)t.focus();}
function renderPages(){swap(els.pages,pagesBar);}
function pagesBar(){const ps=S.draft.pages,n=ps.length,cur=pg(),full=n>=M.LIMITS2.pages,i=S.page;
  const tabs=h('div',{class:'fe-pagetabs',role:'tablist','aria-label':'Pages'},ps.map((p,k)=>h('button',{type:'button',role:'tab',id:'fe-page-'+k,class:'fe-pagetab','aria-selected':String(k===i),tabindex:k===i?0:-1,'data-page':p.id,
    'data-at':'pages['+k+'].id',onclick:()=>setPage(k),onkeydown:e=>{const d={ArrowRight:1,ArrowLeft:-1,Home:-k,End:n-1-k}[e.key];if(d===undefined)return;e.preventDefault();setPage((k+d+n)%n);}},
    h('span',{class:'fe-pagename'},p.name),ruleBadge(p,k).map(([ic,t])=>h('small',{class:'fe-pagebadge'},icon(ic),t)))),
    h('button',{type:'button',class:'fe-pagetab fe-addpage','aria-expanded':String(!!S.addMenu),'aria-controls':'fe-addmenu',disabled:full,title:full?'Six pages is the most a face holds':'',
      onclick:()=>{S.addMenu=!S.addMenu;renderPages();if(S.addMenu){const f=root.querySelector('#fe-newpage');if(f){f.focus();f.select();}}}},'+ Add page'));
  const out=[tabs];
  if(S.addMenu&&!full){const name=h('input',{id:'fe-newpage',value:'Page '+(n+1),maxlength:48,autocomplete:'off',onkeydown:e=>{if(e.key==='Enter'){e.preventDefault();addPage(false);}if(e.key==='Escape'){S.addMenu=false;renderPages();}}});
    out.push(h('div',{class:'fe-addmenu',id:'fe-addmenu',role:'group','aria-label':'Add a page'},h('label',{class:'fe-field',for:'fe-newpage'},h('span',{},'Name'),name),
      h('button',{type:'button',class:'primary',onclick:()=>addPage(false)},'Blank page'),h('button',{type:'button',class:'secondary',onclick:()=>addPage(true)},'Duplicate '+cur.name),
      h('button',{type:'button',class:'ghost',onclick:()=>{S.addMenu=false;renderPages();}},'Cancel'),
      h('p',{class:'fe-help'},'A blank page starts with Home’s notification and agent-card slots, so agents land in the same place.')));}
  out.push(h('div',{class:'fe-pagetools',role:'group','aria-label':'This page'},
    h('label',{class:'fe-field',for:'fe-page-name'},h('span',{},i===0?'Home page name':'Page name'),h('input',{id:'fe-page-name',value:cur.name,maxlength:48,autocomplete:'off','data-at':'pages['+i+'].name',
      onchange:e=>{const v=M.trimName(e.target.value);if(!M.pageName(v)){ctx.status(ERR.face_page_invalid,'error');return renderPages();}if(v===cur.name)return;const old=cur.name;cur.name=v;commit('Renamed '+old+' to '+v);},
      onkeydown:e=>{if(e.key==='Enter'){e.preventDefault();e.target.dispatchEvent(new Event('change'));}}})),
    h('button',{type:'button',class:'secondary',disabled:i<=1,'aria-label':'Move '+cur.name+' left',onclick:()=>movePage(-1)},'Move left'),
    h('button',{type:'button',class:'secondary',disabled:i===0||i===n-1,'aria-label':'Move '+cur.name+' right',onclick:()=>movePage(1)},'Move right'),
    h('button',{type:'button',class:'secondary',disabled:full,onclick:()=>addPage(true)},'Duplicate'),
    i===0?h('span',{class:'fe-help'},'Home shows whenever no schedule or motion rule applies.'):confirmBtn('page-'+cur.id,'Delete page','Delete '+cur.name+'?',deletePage)));
  return out;}
function addPage(dup){const input=root.querySelector('#fe-newpage'),src=pg(),need=dup?src.containers.length:2,apps=dup?src.containers.reduce((n,c)=>n+c.apps.length,0):2;
  if(boxesAll()+need>M.LIMITS2.containers||appsAll()+apps>M.LIMITS2.placements)return ctx.status('All pages together hold at most 60 boxes and 90 apps. Remove some first.','error');
  let p;if(dup)p=M.duplicatePage(S.draft,S.page);else{const v=M.trimName(input?input.value:'');if(!M.pageName(v))return ctx.status('Name the page first: '+ERR.face_page_invalid,'error');p=M.addPage(S.draft,S.catalog,v);}
  if(!p)return ctx.status('Six pages is the most a face holds.','error');S.addMenu=false;S.page=S.draft.pages.length-1;S.sel=-1;S.cyc={};S.vis={};
  ctx.status((dup?'Duplicated '+src.name+' as ':'Added ')+p.name+'. Give it a time in Schedules or the motion rule in Motion.');commit((dup?'Duplicated ':'Added ')+p.name);
  const t=root.querySelector('#fe-page-'+S.page);if(t)t.focus();}
function movePage(d){if(!M.movePage(S.draft,S.page,d))return;S.page+=d;commit('Moved '+pg().name+(d<0?' left':' right'));const b=root.querySelector(d<0?'[aria-label^="Move"][aria-label$="left"]':'[aria-label^="Move"][aria-label$="right"]');if(b&&!b.disabled)b.focus();}
function deletePage(){const p=pg(),r=S.draft.rules,lost=r.windows.filter(w=>w.page===p.id).length,motion=r.motion.page===p.id;if(!M.removePage(S.draft,S.page))return;S.page=Math.max(0,S.page-1);S.sel=-1;
  ctx.status('Deleted '+p.name+(lost?', its '+lost+' page time'+(lost>1?'s':''):'')+(motion?(lost?' and':',')+' the motion rule':'')+'. Undo brings it back.');commit('Deleted '+p.name);}

/* Now showing: a schedule prediction from the Mirror's clock and zone (never the browser's), with the saved face. Motion isn't predicted. */
function nowShowing(){if(!S||!S.saved||!els.now)return;const c=S.clock;if(!c){els.now.hidden=true;return;}els.now.hidden=false;
  const face=S.saved,epoch=c.epochS+Math.floor((Date.now()-c.at)/1000),name=id=>(face.pages.find(p=>p.id===id)||face.pages[0]).name;
  if(!c.clockValid){els.now.replaceChildren(h('b',{},'The Mirror’s clock isn’t set yet'),' · it shows '+face.pages[0].name+' and schedules wait until it is.');return;}
  const at=e=>{const l=M.localTime(e,c.tz);return M.activePage(face,{...l,clockValid:true},{state:'unknown',monoS:0,generation:0},null);},r=at(epoch);
  const parts=[h('b',{},r.asleep?'The Mirror is asleep now':'The Mirror is showing '+name(r.page)+' now')];
  // The next edge that changes what shows (an edge inside another window changes nothing); a week of edges at most.
  let edge=epoch-epoch%60,b=r.nextBoundary,n=null;for(let k=0;b!==null&&k<64;k++){edge+=b*60;n=at(edge);if(n.page!==r.page||n.asleep!==r.asleep)break;b=n.nextBoundary;n=null;}
  if(n){const l=M.localTime(edge,c.tz),t=Math.floor(l.minute/60)+':'+String(l.minute%60).padStart(2,'0'),day=l.day===M.localTime(epoch,c.tz).day?'':' '+M.WEEK[l.day];
    parts.push(' · '+(n.asleep?'sleeps at '+t+day:r.asleep?'wakes to '+name(n.page)+' at '+t+day:name(n.page)+' at '+t+day));}
  parts.push(h('small',{},'Schedule prediction from the Mirror’s clock ('+c.tz+'), saved face'+(face.rules.motion.page?'; motion isn’t predicted':'')+'.'));els.now.replaceChildren(...parts);}

/* Schedules and Motion: the rules of the same document, saved with the same bar. */
const DAYS=[1,2,3,4,5,6,0];
function dayPicker(id,at,list,fn){return h('fieldset',{class:'fe-days','data-at':at},h('legend',{},'Days'),DAYS.map(d=>h('label',{class:'fe-day',for:id+'-'+d},
  h('input',{id:id+'-'+d,type:'checkbox',checked:list.includes(d),onchange:e=>fn(e.target.checked?[...list,d].sort((a,b)=>a-b):list.filter(x=>x!==d))}),h('span',{},M.WEEK[d]))));}
const timeIn=(id,label,at,val,fn)=>h('label',{class:'fe-field',for:id},h('span',{},label),h('input',{id,type:'time',step:60,value:val,required:true,'data-at':at,onchange:e=>{if(/^\d\d:\d\d$/.test(e.target.value))fn(e.target.value);else render();}}));
function renderRules(){if(S.view==='schedules')swap(els.sched,schedules);else swap(els.motion,motion);mark();}
function schedules(){const r=S.draft.rules,sl=r.sleep,set=(f,what)=>{f();commit(what);},others=S.draft.pages.slice(1);
  const sleep=h('fieldset',{class:'fe-set fe-card-set','data-at':'rules.sleep'},h('legend',{},'Sleep time'),
    h('label',{class:'fe-tick',for:'fe-sleep-on'},h('input',{id:'fe-sleep-on',type:'checkbox',checked:sl.enabled,onchange:e=>set(()=>sl.enabled=e.target.checked,e.target.checked?'Sleep time on':'Sleep time off')}),h('span',{},'Let the face sleep at night')),
    h('p',{class:'fe-help'},'While asleep the glass shows only agent cards and notifications. The page that would show underneath stays chosen.'),
    sl.enabled?[h('div',{class:'fe-row2'},timeIn('fe-sleep-start','From','rules.sleep.start',sl.start,v=>set(()=>sl.start=v,'Sleep from '+v)),timeIn('fe-sleep-end','To','rules.sleep.end',sl.end,v=>set(()=>sl.end=v,'Sleep until '+v))),
      dayPicker('fe-sleep-day','rules.sleep.days',sl.days,v=>set(()=>sl.days=v,'Sleep days changed')),
      h('label',{class:'fe-tick',for:'fe-sleep-wake'},h('input',{id:'fe-sleep-wake',type:'checkbox',checked:sl.wakeOnMotion,onchange:e=>set(()=>sl.wakeOnMotion=e.target.checked,'Wake on motion '+(e.target.checked?'on':'off'))}),h('span',{},'Wake when someone is in front')),
      h('p',{class:'fe-help'},'Overnight times belong to the day they start: Friday 22:30–6:30 runs into Saturday morning.')]:null);
  const rows=r.windows.map((w,j)=>{const A='rules.windows['+j+']';return h('li',{class:'fe-window','data-at':A},
    h('div',{class:'fe-window-head'},h('b',{},'Page time '+(j+1)),h('span',{class:'fe-app-tools'},
      h('button',{type:'button',class:'ghost','aria-label':'Move page time '+(j+1)+' up',disabled:j===0,onclick:()=>set(()=>{[r.windows[j-1],r.windows[j]]=[r.windows[j],r.windows[j-1]];},'Page time moved up')},'↑'),
      h('button',{type:'button',class:'ghost','aria-label':'Move page time '+(j+1)+' down',disabled:j===r.windows.length-1,onclick:()=>set(()=>{[r.windows[j+1],r.windows[j]]=[r.windows[j],r.windows[j+1]];},'Page time moved down')},'↓'),
      h('button',{type:'button',class:'ghost','aria-label':'Remove page time '+(j+1),onclick:()=>set(()=>r.windows.splice(j,1),'Page time removed')},'Remove'))),
    h('div',{class:'fe-window-grid'},pick('fe-w-page-'+j,'Show',A+'.page',w.page,others.map(p=>[p.id,p.name]),v=>set(()=>w.page=v,'Page time shows '+v)),
      timeIn('fe-w-start-'+j,'From',A+'.start',w.start,v=>set(()=>w.start=v,'Page time from '+v)),timeIn('fe-w-end-'+j,'To',A+'.end',w.end,v=>set(()=>w.end=v,'Page time until '+v))),
    dayPicker('fe-w-day-'+j,A+'.days',w.days,v=>set(()=>w.days=v,'Page time days changed')),h('p',{class:'fe-help'},M.rangeText(w)));});
  const canAddW=others.length&&r.windows.length<M.LIMITS2.windows;
  const windows=h('fieldset',{class:'fe-set fe-card-set','data-at':'rules.windows'},h('legend',{},'Page times'),
    h('p',{class:'fe-help'},others.length?'Show another page at set times. When two times overlap, the higher one in this list wins.':'Add a page in Face first; Home shows the rest of the time.'),
    h('ol',{class:'fe-windows'},rows),h('div',{class:'actions'},h('button',{type:'button',class:'secondary',disabled:!canAddW,title:r.windows.length>=M.LIMITS2.windows?'Twelve page times is the most a face holds':'',
      onclick:()=>{r.windows.push({page:others[0].id,start:'09:00',end:'10:00',days:[1,2,3,4,5]});commit('Added a page time');const f=root.querySelector('#fe-w-page-'+(r.windows.length-1));if(f)f.focus();}},'Add page time')));
  const colour=id=>Math.max(0,S.draft.pages.findIndex(p=>p.id===id));
  const strip=h('figure',{class:'fe-week'},h('figcaption',{},'The week at a glance'),h('div',{class:'fe-hours','aria-hidden':'true'},['0:00','6:00','12:00','18:00','24:00'].map(t=>h('span',{},t))),
    DAYS.map(d=>{const segs=M.dayStrip(S.draft,d),label=M.WEEK[d]+': '+segs.map(g=>(g.kind==='sleep'?'asleep':g.kind==='window'?(S.draft.pages[colour(g.page)]||{}).name:S.draft.pages[0].name)+' '+M.clockText(String(Math.floor(g.from/60)).padStart(2,'0')+':'+String(g.from%60).padStart(2,'0'))).join(', ');
      return h('div',{class:'fe-strip-row'},h('span',{class:'fe-strip-day'},M.WEEK[d]),h('div',{class:'fe-strip',role:'img','aria-label':label},segs.map(g=>vars(h('i',{'data-kind':g.kind,'data-tone':g.kind==='window'?String(colour(g.page)%6):null}),{from:g.from,to:g.to}))));}),
    h('p',{class:'fe-legend'},h('span',{'data-kind':'sleep'},'Asleep'),h('span',{'data-kind':'home'},S.draft.pages[0].name),others.map(p=>h('span',{'data-kind':'window','data-tone':String(colour(p.id)%6)},p.name))));
  return [h('div',{class:'fe-rules-grid'},h('div',{class:'fe-rules-col'},sleep,windows),strip)];}
function motion(){const m=S.draft.rules.motion,set=(f,what)=>{f();commit(what);},others=S.draft.pages.slice(1);
  return [h('fieldset',{class:'fe-set fe-card-set','data-at':'rules.motion'},h('legend',{},'Show a page when someone is in front of the Mirror'),
    pick('fe-motion-page','Page','rules.motion.page',m.page===null?'':m.page,[['','None'],...others.map(p=>[p.id,p.name])],v=>set(()=>m.page=v===''?null:v,v===''?'Motion shows no page':'Motion shows '+v)),
    others.length?null:h('p',{class:'fe-help'},'Add a page in Face first. Home can’t be the motion page: it already shows when nothing else does.'),
    m.page!==null?[h('div',{class:'fe-row2'},num('fe-motion-hold','Stay for','rules.motion.holdS',m.holdS,5,3600,1,v=>set(()=>m.holdS=Math.max(5,Math.min(3600,ints(v))),'Stays for '+ints(v)+' s'),'s')),
      h('div',{class:'fe-row2'},num('fe-motion-in','Fade in','rules.motion.fadeInMs',m.fadeInMs/1000,0,5,0.1,v=>set(()=>m.fadeInMs=Math.max(0,Math.min(5000,secs(v))),'Fade in changed'),'s'),
        num('fe-motion-out','Fade out','rules.motion.fadeOutMs',m.fadeOutMs/1000,0,5,0.1,v=>set(()=>m.fadeOutMs=Math.max(0,Math.min(5000,secs(v))),'Fade out changed'),'s')),
      h('p',{class:'fe-help'},'It shows for the stay time after the motion that started it; more motion during that time doesn’t extend it. Motion beats page times; it wakes a sleeping face only if “Wake when someone is in front” is on in Schedules.')]:null,
    h('p',{class:'fe-sensor',role:'status'},h('i',{class:'fe-dot','data-state':'unknown'}),'Motion sensor not reporting — ',h('a',{href:'#services'},'turn it on in Services'),'.'),
    h('p',{class:'fe-help'},'Turning the sensor on is a separate step; saving the face never does. Mirrors on older display software show the scheduled page only.'))];}
