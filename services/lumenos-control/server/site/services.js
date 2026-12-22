/* Owner-only service controls. All server strings become text nodes; no markup or shell.
   One compact row per service, grouped by purpose. The Mirror password is asked for only
   when a change turns on a camera or microphone service, in one shared confirm dialog. */
const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const ERRORS={service_privacy_blocked:'Camera or microphone access is blocked. Allow it in Camera & microphone before starting this service.',service_not_configured:'Complete this service’s local setup before turning it on.',service_registry_changed:'The service registration changed while you were confirming. Refresh, review it and try again.',service_conflict:'Another motion detector is running or set to Automatic. Turn it Off before using this one.',service_is_off:'Choose Manual or Automatic before starting this service.',service_password_required:'Confirm your Mirror password before enabling a camera or microphone service.',service_registry_unavailable:'The service registry is unavailable. Nothing was changed. Ask the owner to check the installation.',service_unavailable:'Service control is unavailable. Refresh to check its actual state before retrying.',service_command_failed:'The service did not confirm the change. Refresh to check what is running before retrying.',service_start_unconfirmed:'The service did not start. Refresh to check its status.',service_rate_limited:'Too many changes. Wait one minute before trying again.',service_mode_unconfirmed:'The start mode was not confirmed. Refresh before retrying.'};
const GROUPS=[['Presence',['motion','presence-cam'],'Pick one motion detector. Pages and the dimmer follow whichever is on.'],['Display',['dim','lightsensor']],['Voice',['wakeword']]];
const MODES=[['off','Off'],['manual','Manual'],['automatic','Automatic']];
const SVG='http://www.w3.org/2000/svg';
let mounted,api,status,signin,busy=false,dialog;const openDetails=new Set();
function button(label,fn,cls='secondary'){const b=node('button',label,cls);b.type='button';b.onclick=fn;return b;}
function icon(id){const s=document.createElementNS(SVG,'svg');s.setAttribute('class','icon');s.setAttribute('aria-hidden','true');const u=document.createElementNS(SVG,'use');u.setAttribute('href','#'+id);s.append(u);return s;}
function errorMessage(error){return ERRORS[error.code]||(error.code?.startsWith('service_')?'Service control did not confirm the request. Refresh to check the actual state before retrying.':error.message)||'The change was not confirmed. Refresh before retrying.';}
const sensorOf=row=>row.uses.includes('camera')?'camera':row.uses.includes('microphone')?'microphone':null;
const turnsOn=body=>body.action==='start'||body.action==='restart'||body.mode==='manual'||body.mode==='automatic';
function lock(){busy=true;mounted.setAttribute('aria-busy','true');mounted.querySelectorAll('button,input').forEach(x=>x.disabled=true);}
function unlock(){busy=false;mounted.removeAttribute('aria-busy');}
function setResult(text,tone){const r=mounted.querySelector('.svc-result');r.textContent=text;r.dataset.tone=tone;}

/* One shared password dialog. Resolves to the typed password, or null when cancelled. */
function askPassword(row,verb,problem){
  if(!dialog){
    dialog=node('dialog',undefined,'svc-confirm');dialog.setAttribute('aria-labelledby','svc-confirm-title');
    const form=node('form');form.method='dialog';
    const title=node('h2','Confirm with your Mirror password');title.id='svc-confirm-title';
    const label=node('label','Mirror password');label.className='field';const input=node('input');input.type='password';input.autocomplete='current-password';input.maxLength=256;input.required=true;label.append(input);
    const actions=node('div',undefined,'actions');const cancel=button('Cancel',()=>dialog.close('cancel'));const ok=node('button','Turn on','primary');ok.type='submit';ok.value='ok';actions.append(ok,cancel);
    form.append(title,node('p','','svc-confirm-why'),node('p','','svc-confirm-problem'),label,actions);dialog.append(form);document.body.append(dialog);
    dialog.addEventListener('cancel',()=>dialog.returnValue='cancel');
  }
  const input=dialog.querySelector('input'),sensor=sensorOf(row);
  dialog.querySelector('.svc-confirm-why').textContent=row.name+' will use the '+sensor+'. Enter your Mirror password to confirm.';
  dialog.querySelector('.svc-confirm-problem').textContent=problem||'';
  dialog.querySelector('button[type=submit]').textContent=verb;
  input.value='';dialog.returnValue='';dialog.showModal();input.focus();
  return new Promise(resolve=>dialog.addEventListener('close',()=>{const value=dialog.returnValue==='ok'&&input.value?input.value:null;input.value='';resolve(value);},{once:true}));
}

async function read(){
  if(busy)return false;lock();setResult('Checking services…','info');
  try{const value=await api('/owner/services');if(!Array.isArray(value.services))throw Error('The service list was not received. Refresh to try again.');render(value.services);setResult('Checked '+new Date().toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})+'.','info');return true;}
  catch(error){mounted.querySelectorAll('.svc-state').forEach(chip=>{chip.textContent='Not checked';chip.dataset.state='unknown';});if(error.status===401)signin(error.message);else setResult(errorMessage(error)+' Controls stay unavailable until the status is checked.','error');return false;}
  finally{unlock();mounted.querySelector('.svc-refresh').disabled=false;}
}
async function change(row,body,verb){
  if(busy)return;
  const panel=mounted.querySelector('.svc-row[data-id="'+CSS.escape(row.id)+'"] .svc-feedback');
  const needsPassword=!!sensorOf(row)&&turnsOn(body);let problem='',message,failed=false;
  for(;;){
    if(needsPassword){const password=await askPassword(row,verb,problem);if(password===null){if(panel)panel.textContent='';if(problem){await read();setResult('Change cancelled. Nothing was changed.','info');}return;}body.password=password;}
    lock();if(panel)panel.textContent='Applying…';
    try{await api('/owner/services/'+row.id,'POST',body);message=row.name+': change confirmed.';failed=false;}
    catch(error){failed=true;message=errorMessage(error);
      if(needsPassword&&(error.code==='login_failed'||error.code==='service_password_required')){unlock();if(panel)panel.textContent='';problem='Password not confirmed. Try again.';setResult('Password not confirmed.','error');continue;}
      if(error.status===401&&error.code!=='service_password_required'&&error.code!=='login_failed')signin(error.message);}
    finally{delete body.password;unlock();}
    break;
  }
  const checked=await read();if(!checked){failed=true;message+=' Status could not be refreshed. Refresh before another change.';}
  setResult(message,failed?'error':'info');status(message,failed?'error':'info');
  const again=mounted.querySelector('.svc-row[data-id="'+CSS.escape(row.id)+'"] .svc-feedback');if(again&&failed)again.textContent=message;
}
function attention(row,rows){
  const blocked=row.privacy_blocked?.length?row.privacy_blocked.join(' and '):'';
  if(!row.available)return{text:'Not installed on this Mirror.'};
  if(row.inconsistent){
    const bootOff=row.enabled==='enabled'&&!row.requires_ok&&['inactive','failed'].includes(row.active);
    if(bootOff)return{text:'Set to start at boot but switched off here.'+(blocked?' Allow '+blocked+' access first to use it.':''),fix:['Turn off at boot',{mode:'off'}]};
    if(!row.requires_ok&&['active','activating','deactivating'].includes(row.active))return{text:'Still running although it is switched off.',fix:['Stop it',{action:'stop'}]};
    return{text:'Its settings and running state do not match.',fix:['Turn off',{mode:'off'}]};
  }
  if(blocked)return{text:blocked[0].toUpperCase()+blocked.slice(1)+' access is off.',link:['Allow in Camera & microphone','#privacy']};
  if(row.configured===false)return{text:'Needs local setup before it can turn on.'};
  const rival=rows.find(x=>row.conflicts.includes(x.id)&&(x.active==='active'||x.mode==='automatic'));
  if(rival&&row.mode==='off')return{text:rival.name+' is the motion detector in use.',quiet:true};
  return null;
}
function rowFor(row,rows){
  const active=row.active==='active',blocked=!!row.privacy_blocked?.length,usable=row.available&&!blocked&&row.configured!==false;
  const card=node('article',undefined,'svc-row');card.dataset.id=row.id;
  const main=node('div',undefined,'svc-main');const heading=node('header');heading.append(node('h2',row.name));
  const state=row.available?(active?'Running':row.active==='failed'?'Failed (exit '+row.exit_code+')':row.active==='inactive'?'Stopped':row.active):'Unavailable';
  const chip=node('span',state,'chip svc-state');chip.dataset.state=!row.available?'unknown':active?'running':row.active==='failed'?'failed':'stopped';heading.append(chip);
  const sensor=sensorOf(row);if(sensor){const tag=node('span',undefined,'svc-sensor');tag.append(icon(sensor==='camera'?'i-camera':'i-mic'),document.createTextNode(sensor==='camera'?'Camera':'Microphone'));heading.append(tag);}
  main.append(heading,node('p',row.description,'svc-desc'));
  const note=attention(row,rows);
  if(note){const p=node('p',note.text+' ',note.quiet?'svc-note':'svc-warning');if(note.fix)p.append(button(note.fix[0],()=>change(row,{...note.fix[1]},note.fix[0]),'svc-link'));if(note.link){const a=node('a',note.link[0]);a.href=note.link[1];p.append(a);}main.append(p);}
  const controls=node('div',undefined,'svc-controls');
  const seg=node('div',undefined,'svc-modes');seg.setAttribute('role','group');seg.setAttribute('aria-label','Start mode for '+row.name);
  for(const [value,name] of MODES){const b=button(name,()=>{if(row.mode!==value)change(row,{mode:value},value==='off'?'Turn off':'Turn on');},'svc-mode');b.setAttribute('aria-pressed',String(row.mode===value));b.disabled=!row.available||(value!=='off'&&!usable);seg.append(b);}
  controls.append(seg);
  const power=active||['activating','deactivating'].includes(row.active)?button('Stop',()=>change(row,{action:'stop'},'Stop')):button('Start',()=>change(row,{action:'start'},'Start'));
  power.classList.add('svc-power');power.disabled=!row.available||(power.textContent==='Start'&&(!usable||row.mode==='off'));
  if(row.mode==='off'&&power.textContent==='Start'){power.hidden=true;}
  controls.append(power);
  const more=node('details',undefined,'svc-more');more.open=openDetails.has(row.id);more.addEventListener('toggle',()=>{if(more.open)openDetails.add(row.id);else openDetails.delete(row.id);});const summary=node('summary','Details');more.append(summary);
  const boot={enabled:'Yes','enabled-runtime':'This boot only',disabled:'No',static:'Managed by another service',masked:'Blocked',indirect:'Not directly',generated:'System-managed'}[row.enabled]||'Not confirmed';
  const dl=node('dl');const pair=(k,v)=>{dl.append(node('dt',k),node('dd',v));};
  pair('Starts at boot',boot);pair('Switched on here',!row.available?'Not confirmed':row.requires_ok?'Yes':'No');
  if(row.since&&active)pair('Running since',row.since);
  if(row.uses.length)pair('Uses',row.uses.join(', '));
  if(row.conflicts.length)pair('Can’t run with',rows.filter(x=>row.conflicts.includes(x.id)).map(x=>x.name).join(', ')||row.conflicts.join(', '));
  more.append(dl);
  if(sensor)more.append(node('p','Turning it on asks for your Mirror password. Stopping it does not stop other users of the '+sensor+'.','hint'));
  const restart=button('Restart',()=>change(row,{action:'restart'},'Restart'));restart.disabled=!usable||row.mode==='off'||!active;if(active)more.append(restart);
  const panel=node('p','','svc-feedback');panel.setAttribute('aria-live','polite');
  card.append(main,controls,more,panel);return card;
}
function render(rows){
  const target=mounted.querySelector('.svc-list');target.replaceChildren();
  if(!rows.length){target.append(node('p','No background services are registered on this build.','hint'));return;}
  const placed=new Set();
  const groups=GROUPS.map(([title,ids,note])=>[title,ids.map(id=>rows.find(r=>r.id===id)).filter(Boolean),note]);
  groups.forEach(g=>g[1].forEach(r=>placed.add(r.id)));
  const rest=rows.filter(r=>!placed.has(r.id));if(rest.length)groups.push(['Other',rest]);
  for(const [title,list,note] of groups){
    if(!list.length)continue;
    const section=node('section',undefined,'svc-group');section.append(node('h3',title));if(note)section.append(node('p',note,'hint svc-group-note'));
    const box=node('div',undefined,'svc-box');for(const row of list)box.append(rowFor(row,rows));section.append(box);target.append(section);
  }
}
export async function mount(options){
  ({api,status,signin}=options);mounted=document.getElementById('view-services');
  if(!mounted.dataset.mounted){
    const css=node('link');css.rel='stylesheet';css.href='/services.css';document.head.append(css);
    const head=node('header',undefined,'view-head');
    head.append(node('h1','Services'),node('p','Background services on your Mirror. Off stops a service. Manual lets you start it yourself. Automatic also starts it at boot.','lede'));
    const bar=node('div',undefined,'svc-bar');const result=node('p','','svc-result');result.setAttribute('role','status');
    const refresh=button('Refresh',read,'secondary svc-refresh');refresh.setAttribute('aria-label','Refresh services');bar.append(result,refresh);
    mounted.append(head,bar,node('div',undefined,'svc-list'));mounted.dataset.mounted='true';
  }
  await read();
}
