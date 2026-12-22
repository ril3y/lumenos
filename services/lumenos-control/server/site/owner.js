import qrcode from '/qrcode.js';
const $=id=>document.getElementById(id);let csrf='',revision=0;
let statusTimer;
const status=(text,tone='info',retry)=>{const el=$('status');clearTimeout(statusTimer);el.textContent=text;el.dataset.tone=tone;
  if(retry){const b=document.createElement('button');b.type='button';b.className='secondary';b.textContent=retry.label;b.onclick=retry.onclick;el.append(' ',b);}
  if(text&&tone!=='error')statusTimer=setTimeout(()=>{el.textContent='';},4500);};
async function api(path,method='GET',body){
  const response=await fetch(path,{method,credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:body===undefined?undefined:JSON.stringify(body)});
  const value=await response.json();if(!response.ok){const error=Error(({clock_not_synchronized:'Waiting for the Mirror clock to synchronize. Try again when it is online.',authentication_unavailable:'Sign-in service is busy or unavailable. Wait a moment and try again.',authentication_backoff:'Sign-in is cooling down after failed attempts. Try again in a minute.',login_failed:'Password not confirmed. Use the password set in lemonshatter after first boot finishes.',csrf_required:'Sign in again before making this change.',owner_login_required:'Please sign in.',owner_session_expired:'Your session ended. Reload to sign in.',rate_limited:'Too many attempts. Wait a few minutes and try again.',settings_revision_changed:'Settings changed in another window. Reload and try again.'})[value.error]||value.error||'Request failed');error.status=response.status;error.code=value.error;error.at=value.at;throw error;}return value;
}
async function action(form,fn,done='Saved.'){const button=form.querySelector('button');button.disabled=true;status('Working…');try{const r=await fn();status(r===false?'Cancelled. Nothing was changed.':done);}catch(error){status(error.message,'error');}finally{button.disabled=false;}}
/* One password dialog for every change that needs the Mirror password; no inline password fields.
   withPassword(opts, run): asks, calls run(password), reopens with "Password not confirmed" on a refused
   password, resolves {ok:true,value} or {cancelled:true,retried} (retried = a refused attempt happened). */
let pwDialog;
function askPassword({why,verb,danger=false,problem=''}){
  if(!pwDialog){
    pwDialog=el('dialog','pw-confirm');pwDialog.setAttribute('aria-labelledby','pw-confirm-title');
    const form=el('form');form.method='dialog';const title=el('h2','','Confirm with your Mirror password');title.id='pw-confirm-title';
    const label=el('label','field','Mirror password');const input=el('input');input.type='password';input.autocomplete='current-password';input.maxLength=256;input.required=true;label.append(input);
    const actions=el('div','actions');const ok=el('button','primary');ok.type='submit';ok.value='ok';const cancel=el('button','secondary','Cancel');cancel.type='button';cancel.onclick=()=>pwDialog.close('cancel');actions.append(ok,cancel);
    form.append(title,el('p','pw-why'),el('p','pw-problem'),label,actions);pwDialog.append(form);document.body.append(pwDialog);
    pwDialog.addEventListener('cancel',()=>{pwDialog.returnValue='cancel';});
  }
  const input=pwDialog.querySelector('input'),ok=pwDialog.querySelector('button[type=submit]');
  pwDialog.querySelector('.pw-why').textContent=why||'';pwDialog.querySelector('.pw-problem').textContent=problem;
  ok.textContent=verb||'Confirm';ok.className=danger?'danger':'primary';
  input.value='';pwDialog.returnValue='';pwDialog.showModal();input.focus();
  return new Promise(resolve=>pwDialog.addEventListener('close',()=>{const value=pwDialog.returnValue==='ok'&&input.value?input.value:null;input.value='';resolve(value);},{once:true}));
}
const refusedPassword=e=>e&&(e.code==='login_failed'||/_password_required$/.test(e.code||''));
async function withPassword(opts,run){
  let problem='',retried=false;
  for(;;){
    const password=await askPassword({...opts,problem});if(password===null)return{cancelled:true,retried};
    try{return{ok:true,value:await run(password)};}
    catch(error){if(!refusedPassword(error))throw error;retried=true;problem='Password not confirmed. Try again.';}
  }
}
let hideTimer;
function hide(){ clearTimeout(hideTimer); $('key').textContent='';$('agent-setup').value='';$('qr').replaceChildren();$('secret').hidden=true; }
function qr(text){const data=qrcode(0,'M');data.addData(text,'Byte');data.make();const n=data.getModuleCount();const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox',`0 0 ${n+8} ${n+8}`);svg.setAttribute('aria-label','One-time API key QR code');let d='';for(let r=0;r<n;r++)for(let c=0;c<n;c++)if(data.isDark(r,c))d+=`M${c+4} ${r+4}h1v1h-1z`;const path=document.createElementNS(svg.namespaceURI,'path');path.setAttribute('d',d);path.setAttribute('fill','black');svg.append(path);return svg;}
let textScale=1;
async function refresh(){const s=await api('/owner/state');csrf=s.csrf;revision=s.revision;textScale=s.settings.textScale??1;
  $('agent-setup').value=JSON.stringify({base_url:location.origin,certificate_sha256:s.certificate_sha256||'Verify through the owner channel',skill_url:new URL('/agent/skill.md',location.origin).href,openapi_url:new URL('/openapi.json',location.origin).href,credential_storage:'Save the separate one-time key in token_file, mode 0600. It is not included here.',mcp_client_config:{schema:1,base_url:location.origin,token_file:'/ABSOLUTE/PATH/mirror.token',ca_file:'/ABSOLUTE/PATH/mirror.cert.pem'},instructions:'Verify certificate_sha256 before trusting ca_file. Read skill_url and openapi_url. Use mcp_client_config as the private host config; replace the paths. Never put the key in a URL.'},null,2);
  $('settings').elements.scale.value=String(s.settings.textScale??1);$('settings').elements.units.value=s.settings.units;$('settings').elements.sleep.value=s.settings.idleSleepSec;
  $('connection').textContent='API: '+s.api_url+'\nCertificate SHA-256: '+(s.certificate_sha256||'See provisioned fingerprint')+'\n\nMCP client config (replace the absolute paths; save mode 0600):\n'+JSON.stringify({schema:1,base_url:location.origin,token_file:'/ABSOLUTE/PATH/mirror.token',ca_file:'/ABSOLUTE/PATH/mirror.cert.pem'},null,2)+'\n\nHermes registration (on the agent host):\nhermes mcp add mirror --command /ABSOLUTE/PATH/venv/bin/python --args -I /ABSOLUTE/PATH/host/server.py --config /ABSOLUTE/PATH/mirror.json\n\nSave the one-time key to the private token file and the verified certificate to ca_file. Never disable TLS verification.';
  renderKeys(s.keys);renderHome(s);}
const SCOPES={'cards:write':'Show cards','state:read':'Read status'};
const SIZES={'0.85':'Compact','1':'Default','1.25':'Large','1.5':'Extra large'};
const when=t=>new Date(t*1000).toLocaleString([], {dateStyle:'medium',timeStyle:'short'});
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
function renderKeys(keys){
  $('keys-empty').hidden=keys.length>0;
  $('keys').replaceChildren(...keys.map(k=>{const li=el('li');const info=el('div');
    const chips=el('div','chips');k.scopes.forEach(x=>chips.append(el('span','chip',SCOPES[x]||x)));
    info.append(el('p','key-name',k.name),chips,el('p','key-meta','Created '+when(k.created)+' · Last used '+(k.last_used?when(k.last_used):'never')+' · '+(k.expires_at?'Expires '+when(k.expires_at):'Never expires')));
    const form=el('div','revoke');
    const button=el('button','danger','Revoke');button.type='button';button.setAttribute('aria-label','Revoke '+k.name);button.onclick=()=>action(li,async()=>{const r=await withPassword({why:'“'+k.name+'” will stop working immediately. Agents using it lose access to your Mirror.',verb:'Revoke key',danger:true},password=>api('/owner/keys/'+k.id,'DELETE',{password}));if(r.cancelled)return false;await refresh();},'Key revoked.');
    form.append(button);li.append(info,form);return li;}));
}
/* `connected` is the renderer's software heartbeat, not proof the glass is awake or that anyone sees it. */
const hms=()=>new Date().toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
function renderFace(face){
  face=face||{};const state=$('face-state');state.dataset.live=String(!!face.connected);
  state.querySelector('span').textContent=face.connected?'Mirror display connected':'Mirror display not reporting';
  const showing=face.showing||[];$('showing-empty').hidden=showing.length>0;
  const kinds={toast:'Notification',card:'Card',stage:'Full screen'};
  $('showing').replaceChildren(...showing.map(m=>{const li=el('li');li.append(el('b','',m.title||'Untitled '+m.type),el('small','',(kinds[m.placement]||m.placement)+' from '+m.publisher),el('time','',m.remaining_s>=60?Math.round(m.remaining_s/60)+' min left':m.remaining_s+' s left'));return li;}));
  $('home-checked').textContent='Checked '+hms();$('home-checked').dataset.stale='false';
}
function renderHome(s){
  renderFace(s.face);
  $('fact-scale').textContent=SIZES[String(s.settings.textScale??1)]||s.settings.textScale;$('fact-units').textContent=s.settings.units==='C'?'Celsius':'Fahrenheit';
  $('fact-keys').textContent=String(s.keys.length);$('fact-origin').textContent=location.host;preview();
}
let homeBusy=false;
async function refreshHome(){if($('owner').hidden||homeBusy)return;homeBusy=true;$('home-refresh').disabled=true;
  try{const s=await api('/owner/state');renderFace(s.face);$('fact-keys').textContent=String(s.keys.length);}
  catch(error){if(error.status===401){signin(error.message);return;}const c=$('home-checked');c.dataset.stale='true';c.textContent=(c.textContent.startsWith('Checked ')?'Could not check the Mirror. Last c'+c.textContent.slice(1):'Could not check the Mirror')+'.';}
  finally{homeBusy=false;$('home-refresh').disabled=false;}}
$('home-refresh').onclick=refreshHome;
/* No timer polling: each read counts as owner activity, so only an explicit show, return-to-tab or Refresh re-reads. */
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'&&!$('view-home').hidden)refreshHome();});
$('login').onsubmit=e=>{e.preventDefault();const f=e.currentTarget;action(f,async()=>{const result=await api('/owner/login','POST',{password:f.elements.password.value});f.reset();csrf=result.csrf;await refresh();$('login').hidden=true;$('owner').hidden=false;dispatchEvent(new Event('lumenos:signed-in'));},'Signed in.');};
$('settings').onsubmit=e=>{e.preventDefault();const f=e.currentTarget;action(f,async()=>{await api('/owner/settings','PUT',{revision,settings:{units:f.elements.units.value,idleSleepSec:Number(f.elements.sleep.value),textScale:Number(f.elements.scale.value)}});await refresh();});};
$('create').onsubmit=e=>{e.preventDefault();const f=e.currentTarget;action(f,async()=>{hide();const scopes=[];const name=f.elements.name.value;if(f.elements.display.checked)scopes.push('cards:write');if(f.elements.state.checked)scopes.push('state:read');const expires_at=f.elements.days.value?Date.now()/1000+Number(f.elements.days.value)*86400:null;const r=await withPassword({why:'“'+name+'” will be able to '+(scopes.length?scopes.map(x=>({'cards:write':'show cards','state:read':'read display status'})[x]).join(' and '):'do nothing')+' on your Mirror.',verb:'Create key'},password=>api('/owner/keys','POST',{name,scopes,expires_at,password}));if(r.cancelled)return false;const value=r.value;$('key').textContent=value.key;$('qr').append(qr(value.key));$('secret').hidden=false;hideTimer=setTimeout(hide,60000);await refresh();},'Key created.');};
$('hide').onclick=hide;/* Sign-out is only reported once the server confirms it (2xx) or says the session is already gone (401). */
async function logout(token){
  try{await api('/owner/logout','POST',{});status('Signed out.');}
  catch(error){if(error.status===401)status('Signed out.');else{const retry=async()=>{csrf=token;try{await logout(token);}finally{csrf='';}};status('Sign-out not confirmed.','error',{label:'Retry',onclick:retry});}}
}
$('logout').onclick=async()=>{const token=csrf;hide();
  try{await logout(token);}finally{csrf='';$('owner').hidden=true;$('login').hidden=false;}};
window.addEventListener('pagehide',hide);

$('copy-setup').onclick=async()=>{const field=$('agent-setup');try{await navigator.clipboard.writeText(field.value);status('Agent setup copied. Save the key separately.');}catch{field.focus();field.select();status('Select and copy the setup text. Save the key separately.');}};

async function restoreSession(){
  $('login').hidden=true;status('Checking your existing session…');
  try{await refresh();$('owner').hidden=false;status('');show(location.hash.slice(1));}
  catch(error){csrf='';$('owner').hidden=true;$('login').hidden=false;if(error.status===401)status('Sign in with your Mirror password.');else status(error.message,'error');}
}
restoreSession();

/* Sections: hash-routed views inside one page. */
const VIEWS=['home','display','face','schedules','motion','agents','connect','services','updates','privacy'],FACE_VIEWS=['face','schedules','motion'];
function show(view){if(!VIEWS.includes(view))view='home';const wasHidden=$('view-'+view).hidden;for(const v of VIEWS)$('view-'+v).hidden=v!==view;if(FACE_VIEWS.includes(view))face(view);if(view==='services')services();if(view==='updates')updates();if(view==='privacy')privacy();if(view==='home'&&wasHidden)refreshHome();
  document.querySelectorAll('[data-view]').forEach(a=>{if(a.dataset.view===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});scrollTo(0,0);if(!$('owner').hidden)requestAnimationFrame(()=>document.querySelector('[data-view][aria-current=page]')?.scrollIntoView({block:'nearest',inline:'nearest'}));}
document.querySelectorAll('[data-view]').forEach(a=>a.addEventListener('click',e=>{e.preventDefault();history.replaceState(null,'','#'+a.dataset.view);show(a.dataset.view);}));
window.addEventListener('hashchange',()=>show(location.hash.slice(1)));
show(location.hash.slice(1));
/* Face editor: loaded on first visit so the rest of the site never depends on it. On 401 it keeps its draft, asks for sign-in, then retries. */
function signin(message){csrf='';$('owner').hidden=true;$('login').hidden=false;status(message,'error');$('login').elements.password.focus();}
let faceModule;
/* Face, Schedules and Motion are one editor over one face document (one save, one revision); it moves into the view shown. */
async function face(view='face'){if($('owner').hidden)return;const box=$({face:'fe',schedules:'fe-schedules',motion:'fe-motion'}[view]);
  try{faceModule=faceModule||await import('/face.js');}catch{box.removeAttribute('aria-busy');box.replaceChildren(el('p','empty','The face editor is not installed on this Mirror yet.'));return;}
  try{await faceModule.mount({api,status,signin,scale:()=>textScale,view});}catch(error){if(error.status===401)signin('Your session ended. Sign in again to edit the face.');else status(error.message||'Could not load the face editor.','error');}}
function preview(){const f=$('settings').elements;$('preview').style.setProperty('--s',f.scale.value);$('preview-temp').textContent=f.units.value==='C'?'21°C':'70°F';}
$('settings').elements.scale.addEventListener('change',preview);$('settings').elements.units.addEventListener('change',preview);

let servicesModule;
async function services(){if($('owner').hidden)return;try{servicesModule=servicesModule||await import('/services.js');await servicesModule.mount({api,status,signin,withPassword});}catch(error){status(error.message||'Services could not load.','error');}}

let updatesModule;
async function updates(){if($('owner').hidden)return;try{updatesModule=updatesModule||await import('/updates.js');await updatesModule.mount({api,status,signin});}catch(error){status(error.message||'Updates could not load.','error');}}

let privacyModule;
async function privacy(){if($('owner').hidden)return;try{privacyModule=privacyModule||await import('/privacy.js');await privacyModule.mount({api,status,signin,withPassword});}catch(error){status(error.message||'Privacy controls could not load.','error');}}

addEventListener('lumenos:signed-in',()=>show(location.hash.slice(1)));
