/* Owner-only service controls. All server strings become text nodes; no markup or shell. */
const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const ERRORS={service_privacy_blocked:'Camera or microphone access is blocked. Allow it in Camera & microphone before starting this service.',service_not_configured:'Complete this service’s local setup before turning it on.',service_registry_changed:'The service registration changed while you were confirming. Refresh, review it and try again.',service_conflict:'Another presence feeder is running or set to Automatic. Stop it and set it to Off before starting this one.',service_is_off:'Choose Manual or Automatic before starting this service.',service_password_required:'Confirm your Mirror password before enabling a camera or microphone service.',service_registry_unavailable:'The service registry is unavailable. Nothing was changed. Ask the owner to check the installation.',service_unavailable:'Service control is unavailable. Refresh to check its actual state before retrying.',service_command_failed:'The service did not confirm the change. Refresh to check what is running before retrying.',service_start_unconfirmed:'The service did not start. Refresh to check its status.',service_rate_limited:'Too many changes. Wait one minute before trying again.',service_mode_unconfirmed:'The start mode was not confirmed. Refresh before retrying.'};
let mounted,api,status,signin,busy=false;
const modes={automatic:'Automatic',manual:'Manual',off:'Off'};
function button(label,fn,cls='secondary'){const b=node('button',label,cls);b.type='button';b.onclick=fn;return b;}
function errorMessage(error){return ERRORS[error.code]||(error.code?.startsWith('service_')?'Service control did not confirm the request. Refresh to check the actual state before retrying.':error.message)||'The change was not confirmed. Refresh before retrying.';}
async function read(){
  if(busy)return false;busy=true;mounted.setAttribute('aria-busy','true');
  mounted.querySelectorAll('button,select,input').forEach(x=>x.disabled=true);
  const result=mounted.querySelector('.svc-result');result.textContent='Checking services…';result.dataset.tone='info';
  try{const value=await api('/owner/services');if(!Array.isArray(value.services))throw Error('The service list was not received. Refresh to try again.');render(value.services);result.textContent='Checked '+new Date().toLocaleTimeString()+'.';return true;}
  catch(error){mounted.querySelectorAll('.svc-state').forEach(chip=>{chip.textContent='Not checked';chip.dataset.state='unknown';});if(error.status===401)signin(error.message);else{result.textContent=errorMessage(error)+' Controls stay unavailable until the status is checked.';result.dataset.tone='error';}return false;}
  finally{busy=false;mounted.removeAttribute('aria-busy');mounted.querySelector('header button').disabled=false;}
}
async function change(row,body,password,panel){
  if(busy)return;
  const protectedOn=row.uses.some(x=>x==='camera'||x==='microphone')&&(body.action==='start'||body.action==='restart'||body.mode==='manual'||body.mode==='automatic');
  if(protectedOn){if(!password.value){password.focus();panel.textContent='Confirm your Mirror password before turning this service on.';return;}body.password=password.value;}
  password.value='';busy=true;mounted.setAttribute('aria-busy','true');mounted.querySelectorAll('button,select,input').forEach(x=>x.disabled=true);panel.textContent='Applying change…';
  let message,failed=false;
  try{await api('/owner/services/'+row.id,'POST',body);message='Change confirmed.';}
  catch(error){failed=true;message=errorMessage(error);if(error.status===401&&error.code!=='service_password_required'&&error.code!=='login_failed')signin(error.message);}
  finally{busy=false;mounted.removeAttribute('aria-busy');}
  const checked=await read();if(!checked){failed=true;message+=' Status could not be refreshed. Refresh before another change.';}const result=mounted.querySelector('.svc-result');result.textContent=message;result.dataset.tone=failed?'error':'info';status(message,failed?'error':'info');
}
function render(rows){
  const target=mounted.querySelector('.svc-list');target.replaceChildren();
  const order=['motion','dim','lightsensor','presence-cam'];rows=[...rows].sort((a,b)=>(order.indexOf(a.id)<0?99:order.indexOf(a.id))-(order.indexOf(b.id)<0?99:order.indexOf(b.id)));
  if(!rows.length){target.append(node('p','No background services are registered on this build.','hint'));return;}
  for(const row of rows){
    const card=node('article',undefined,'svc-row');const heading=node('header');heading.append(node('h2',row.name));
    const blocked=!!row.privacy_blocked?.length;const active=row.active==='active';const state=row.available?(active?'Running':row.active==='failed'?'Failed (exit '+row.exit_code+')':row.active==='inactive'?'Stopped':row.active):'Unavailable';
    const chip=node('span',state,'chip svc-state');chip.dataset.state=active?'running':row.active==='failed'?'failed':'stopped';heading.append(chip);card.append(heading,node('p',row.description));
    const badges=node('div',undefined,'chips');for(const use of row.uses)badges.append(node('span',use,'chip'));card.append(badges);
    if(row.uses.includes('camera')||row.uses.includes('microphone'))card.append(node('p','Uses '+(row.uses.includes('camera')?'the camera':'the microphone')+'. Turning it on requires your Mirror password. Stopping this service does not stop other users of that sensor.','svc-privacy'));
    if(row.conflicts.length)card.append(node('p','Other motion detector: '+rows.filter(x=>row.conflicts.includes(x.id)).map(x=>x.name).join(', ')+'. Only one motion detector can be enabled.','hint'));
    if(row.since&&active)card.append(node('p','Running since '+row.since,'hint'));
    const boot={enabled:'Yes','enabled-runtime':'This boot only',disabled:'No',static:'Managed by another service',masked:'Blocked',indirect:'Not directly',generated:'System-managed'}[row.enabled]||'Not confirmed';
    card.append(node('p','Start at boot: '+boot+' · Switched on here: '+(!row.available?'Not confirmed':row.requires_ok?'Yes':'No'),'hint'));
    if(row.inconsistent){
      const bootOff=row.enabled==='enabled'&&!row.requires_ok&&['inactive','failed'].includes(row.active);
      const text=bootOff?'Set to start at boot but switched off here. '+(blocked?'Choose Off to tidy this up. To use it, first allow '+row.privacy_blocked.join(' and ')+' access in Camera & microphone.':'Choose Off to tidy this up, or Automatic to use it.')
        :!row.requires_ok&&['active','activating','deactivating'].includes(row.active)?'Still running even though it is switched off here. Choose Stop or Off, then refresh.'
        :'The settings and running state do not match. Refresh, then choose Off to stop it or Automatic to use it.';
      card.append(node('p',text,'svc-warning'));
    }
    if(blocked){const p=node('p','Blocked by '+row.privacy_blocked.join(' and ')+' off. ','svc-warning');const a=node('a','Open Camera & microphone');a.href='#privacy';p.append(a);card.append(p);}
    if(row.configured===false)card.append(node('p','Setup is not complete. This service cannot be turned on until the owner provides its local configuration.','svc-warning'));
    const controls=node('div',undefined,'svc-controls');const label=node('label','Start mode');label.className='field';const select=node('select');select.setAttribute('aria-label','Start mode for '+row.name);
    for(const [value,name]of Object.entries(modes)){const opt=node('option',name);opt.value=value;select.append(opt);}if(modes[row.mode])select.value=row.mode;else{const unknown=node('option','Not available');unknown.value='unknown';select.append(unknown);select.value='unknown';}label.append(select);
    const password=node('input');password.type='password';password.autocomplete='current-password';password.maxLength=256;password.placeholder='Mirror password';password.disabled=!row.available;password.setAttribute('aria-label','Confirm Mirror password for '+row.name);
    const panel=node('p','', 'svc-feedback');panel.setAttribute('aria-live','polite');
    controls.append(label,button('Apply mode',()=>change(row,{mode:select.value},password,panel),'primary'));
    const actions=node('div',undefined,'actions');const start=button('Start',()=>change(row,{action:'start'},password,panel));const stop=button('Stop',()=>change(row,{action:'stop'},password,panel));const restart=button('Restart',()=>change(row,{action:'restart'},password,panel));
    start.disabled=!row.available||blocked||row.configured===false||row.mode==='off'||active;restart.disabled=!row.available||blocked||row.configured===false||row.mode==='off'||!active;stop.disabled=!row.available||(!active&&row.active!=='activating'&&row.active!=='deactivating');
    select.disabled=!row.available;const apply=controls.querySelector('button');const ready=()=>apply.disabled=!row.available||((row.configured===false||blocked)&&select.value!=='off');select.onchange=ready;ready();
    if(!blocked&&row.available&&row.uses.some(x=>x==='camera'||x==='microphone')){const l=node('label','Confirm password for changes that turn this service on');l.className='field svc-password';l.append(password);card.append(l);}
    actions.append(start,stop,restart);card.append(controls,actions);
    if(row.mode==='off')card.append(node('p','Start stays disabled while this service is Off. Choose Manual or Automatic first.','hint'));
    card.append(panel);target.append(card);
  }
}
export async function mount(options){
  ({api,status,signin}=options);mounted=document.getElementById('view-services');
  if(!mounted.dataset.mounted){
    const css=node('link');css.rel='stylesheet';css.href='/services.css';document.head.append(css);
    const head=node('header',undefined,'view-head');head.append(node('h1','Services'),node('p','Control registered background services on your Mirror. Camera and microphone services start only when you enable them.','lede'),button('Refresh services',read));
    const result=node('p','','svc-result');result.setAttribute('role','status');head.append(node('p','Automatic starts now and at boot. Manual lets you start or stop it without starting it at boot. Off stops it until you choose another mode.','hint'));mounted.append(head,result,node('div',undefined,'svc-list'));mounted.dataset.mounted='true';
  }
  await read();
}
