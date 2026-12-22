/* Owner-only camera/microphone permissions; service state is not a hardware mute claim. */
const n=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;};
let root,api,status,signin,busy=false;
const errors={privacy_lock_untrusted:'Service control state could not be trusted. Access was blocked if possible; stopping consumers is not confirmed. Refresh and ask the administrator to repair the control state.',privacy_audit_unavailable:'The change could not be recorded. Blocking was still attempted if requested. Refresh to check the actual state before retrying.',privacy_stop_incomplete:'Access is blocked for future starts, but stopping every consumer was not confirmed. Keep this page open, refresh, then retry Off.',privacy_password_required:'Enter your Mirror password to allow access.',privacy_microphone_blocked:'Allow microphone access before changing its gain or testing it.',privacy_meter_unavailable:'The microphone test needs the protected on-screen indicator. It is not ready on this build.',privacy_gain_unavailable:'This build does not expose an adjustable microphone input gain.',privacy_unavailable:'Privacy controls are unavailable. Refresh to check the actual state before retrying.',service_rate_limited:'Too many changes. Wait one minute, then retry.'};
const message=e=>errors[e.code]||e.message||'The change was not confirmed. Refresh before retrying.';
function button(text,fn,primary=false){const b=n('button',text,primary?'primary':'secondary');b.type='button';b.onclick=fn;return b;}
async function read(){if(busy)return;busy=true;root.setAttribute('aria-busy','true');try{render(await api('/owner/privacy'));}catch(e){if(e.status===401)signin(e.message);else report(message(e),true);}finally{busy=false;root.removeAttribute('aria-busy');}}
function report(text,bad=false){const e=root.querySelector('.privacy-result');e.textContent=text;e.dataset.tone=bad?'error':'info';status(text,bad?'error':'info');}
async function change(path,body,password){
 if(busy)return;
 if(body.allowed){if(!password.value){password.focus();report('Enter your Mirror password to allow access.',true);return;}body.password=password.value;}
 if(password)password.value='';busy=true;root.querySelectorAll('button,input').forEach(e=>e.disabled=true);root.setAttribute('aria-busy','true');report(body.allowed===false?'Blocking access and stopping registered consumers…':'Applying change…');let error,confirmedState;
 try{const result=await api(path,'POST',body);if(result.camera&&result.microphone)confirmedState=result;}catch(e){error=e;if(e.status===401&&e.code!=='privacy_password_required'&&e.code!=='login_failed')signin(e.message);}
 finally{busy=false;root.removeAttribute('aria-busy');}
 if(confirmedState)render(confirmedState);else await read();report(error?message(error):'Change confirmed.',!!error);
}
function render(value){
 const list=root.querySelector('.privacy-list');list.replaceChildren();
 for(const sensor of ['camera','microphone']){
  const row=value[sensor],title=sensor==='camera'?'Camera':'Microphone',card=n('article',undefined,'privacy-card');card.dataset.sensor=sensor;card.append(n('h2',title));
  const blockedRunning=!row.allowed&&row.in_use_now;
  card.append(n('p',row.allowed?'Access allowed — registered services can be enabled.':'Access blocked — new registered service starts are refused.','privacy-state'));
  card.append(n('p',blockedRunning?title+' access is blocked, but a '+sensor+' user is still running. Stop '+sensor+' users below.':row.activity_unknown?'Consumer activity could not be confirmed. Refresh or retry Off.':row.in_use_now?'In use now by a registered consumer.':'No registered consumer is active.','privacy-usage'));
  if(blockedRunning)card.classList.add('privacy-warning');
  card.append(n('p','This reports registered services and fixed brokers. Other processes and a physical hardware mute are not verified.','hint'));
  if(sensor==='camera')card.append(n('p','Camera hardware and LED state have not been verified here. Live camera preview is not available.','hint'));
  const users=n('ul',undefined,'privacy-consumers');for(const r of row.services||[])users.append(n('li',r.name+' · '+(r.available?r.active:'not installed')+(r.privacy_blocked?.length?' · blocked by '+title+' off':'')));
  for(const r of row.brokers||[])if(r.available)users.append(n('li',(r.unit==='camhub.service'?'Camera hub':r.unit)+' · '+r.active));card.append(users);
  const label=n('label','Mirror password to allow access');label.className='field';const password=n('input');password.type='password';password.autocomplete='current-password';password.maxLength=256;password.setAttribute('aria-label','Mirror password for '+title);label.append(password);if(!row.allowed)card.append(label);
  const actions=n('div',undefined,'actions'),allow=button('Allow '+sensor,()=>change('/owner/privacy/'+sensor,{allowed:true},password),!row.allowed&&!blockedRunning&&!row.activity_unknown),block=button((!row.allowed&&(row.in_use_now||row.activity_unknown)?'Stop '+sensor+' users':'Block '+sensor),()=>change('/owner/privacy/'+sensor,{allowed:false},password),row.allowed||blockedRunning||row.activity_unknown);allow.disabled=row.allowed;block.disabled=!row.allowed&&!row.in_use_now&&!row.activity_unknown;actions.append(allow,block);card.append(actions,n('p','Allowing access does not start anything. Choose Automatic or Manual in Services to enable a consumer. Blocking access stops and disables every registered consumer.','hint'));
  if(sensor==='microphone'){
   const meter=row.meter||{},test=button('Test microphone for 5 seconds',()=>change('/owner/privacy/microphone/test',{}));test.disabled=!row.allowed||!meter.available;card.append(test,n('p',!meter.available?'Microphone test unavailable: the protected on-screen recording indicator is not ready on this build. Audio will not be recorded for this test.':!row.allowed?'Allow microphone access to test the input.':'The test shows input level only; audio stays on the Mirror and is not stored.','hint'));
   const gain=row.gain||{};
   if(gain.available){const l=n('label','Microphone input gain');l.className='field';const input=n('input');input.type='range';input.min=0;input.max=100;input.step=1;input.value=gain.percent;input.disabled=!row.allowed;input.setAttribute('aria-label','Microphone input gain');const out=n('output',gain.percent+'%');input.oninput=()=>out.textContent=input.value+'%';const save=button('Save gain',()=>change('/owner/privacy/microphone/gain',{percent:Number(input.value)}));save.disabled=!row.allowed;l.append(input,out);card.append(l,save);}else card.append(n('p','Input gain is not exposed by the current audio configuration.','hint'));
  }
  const link=n('a','Manage services');link.href='#services';card.append(link);list.append(card);
 }
 root.querySelector('.privacy-checked').textContent='Checked '+new Date().toLocaleTimeString()+'. Refresh to check again.';
}
export async function mount(options){({api,status,signin}=options);root=document.getElementById('view-privacy');if(!root.dataset.mounted){const css=n('link');css.rel='stylesheet';css.href='/privacy.css';document.head.append(css);const head=n('header',undefined,'view-head');head.append(n('h1','Camera & microphone'),n('p','Choose whether registered services may use these sensors. Access is blocked until you allow it.','lede'),button('Refresh privacy status',read));const result=n('p','','privacy-result');result.setAttribute('role','status');root.append(head,result,n('p','','privacy-checked'),n('div',undefined,'privacy-list'));root.dataset.mounted='true';}await read();}
