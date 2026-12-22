/* Owner-only camera/microphone permissions; service state is not a hardware mute claim. */
const n=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;};
let root,api,status,signin,withPassword,busy=false;
const errors={privacy_lock_untrusted:'Service control state could not be trusted. Access was blocked if possible; stopping consumers is not confirmed. Refresh and ask the administrator to repair the control state.',privacy_audit_unavailable:'The change could not be recorded. Blocking was still attempted if requested. Refresh to check the actual state before retrying.',privacy_stop_incomplete:'Access is blocked for future starts, but stopping every consumer was not confirmed. Keep this page open, refresh, then retry Off.',privacy_password_required:'Enter your Mirror password to allow access.',privacy_microphone_blocked:'Allow microphone access before changing its gain or testing it.',privacy_meter_unavailable:'The microphone test needs the protected on-screen indicator. It is not ready on this build.',privacy_gain_unavailable:'This build does not expose an adjustable microphone input gain.',privacy_unavailable:'Privacy controls are unavailable. Refresh to check the actual state before retrying.',service_rate_limited:'Too many changes. Wait one minute, then retry.'};
const message=e=>errors[e.code]||e.message||'The change was not confirmed. Refresh before retrying.';
function button(text,fn,primary=false){const b=n('button',text,primary?'primary':'secondary');b.type='button';b.onclick=fn;return b;}
async function read(){if(busy)return false;busy=true;root.setAttribute('aria-busy','true');root.querySelectorAll('.privacy-list button,.privacy-list input').forEach(e=>e.disabled=true);
 try{render(await api('/owner/privacy'));return true;}
 catch(e){root.querySelector('.privacy-checked').textContent='Status not confirmed. Controls stay unavailable until Refresh succeeds.';if(e.status===401)signin(e.message);else{const m=message(e);report(/Refresh/.test(m)?m:m+' Refresh to check the actual state.',true);}return false;}
 finally{busy=false;root.removeAttribute('aria-busy');root.querySelector('.view-head button').disabled=false;}}
function report(text,bad=false){const e=root.querySelector('.privacy-result');e.textContent=text;e.dataset.tone=bad?'error':'info';status(text,bad?'error':'info');}
async function change(path,body){
 if(busy)return;let error,confirmedState;
 const run=async password=>{if(password)body.password=password;busy=true;root.querySelectorAll('button,input').forEach(e=>e.disabled=true);root.setAttribute('aria-busy','true');report(body.allowed===false?'Blocking access and stopping registered consumers…':'Applying change…');
  try{return await api(path,'POST',body);}finally{delete body.password;busy=false;root.removeAttribute('aria-busy');}};
 try{
  let result;
  if(body.allowed){const sensor=path.split('/').pop();const r=await withPassword({why:'Services you turn on will be able to use the '+sensor+'. Nothing starts until you choose it in Services.',verb:'Allow '+sensor},run);
   if(r.cancelled){if(r.retried&&await read())report('Change cancelled. Nothing was changed.');return;}result=r.value;}
  else result=await run();
  if(result&&result.camera&&result.microphone)confirmedState=result;
 }catch(e){error=e;if(e.status===401&&e.code!=='privacy_password_required'&&e.code!=='login_failed')signin(e.message);}
 let fresh=true;if(confirmedState)render(confirmedState);else fresh=await read();
 if(!fresh){report((error?message(error):'Change confirmed.')+' Status could not be refreshed. Refresh before another change.',true);return;}
 report(error?message(error):'Change confirmed.',!!error);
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
  for(const r of row.brokers||[])if(r.available)users.append(n('li',(({'camhub.service':'Camera hub','lumenos-motion.service':'Old motion sensor (retired)'})[r.unit]||r.unit)+' · '+r.active));card.append(users);
  const actions=n('div',undefined,'actions'),allow=button('Allow '+sensor,()=>change('/owner/privacy/'+sensor,{allowed:true}),!row.allowed&&!blockedRunning&&!row.activity_unknown),block=button((!row.allowed&&(row.in_use_now||row.activity_unknown)?'Stop '+sensor+' users':'Block '+sensor),()=>change('/owner/privacy/'+sensor,{allowed:false}),row.allowed||blockedRunning||row.activity_unknown);allow.disabled=row.allowed;block.disabled=!row.allowed&&!row.in_use_now&&!row.activity_unknown;actions.append(allow,block);card.append(actions,n('p','Allowing access does not start anything. Choose Automatic or Manual in Services to enable a consumer. Blocking access stops and disables every registered consumer.','hint'));
  if(sensor==='microphone'){
   const meter=row.meter||{},test=button('Test microphone for 5 seconds',()=>change('/owner/privacy/microphone/test',{}));test.disabled=!row.allowed||!meter.available;card.append(test,n('p',!meter.available?'Microphone test unavailable: the protected on-screen recording indicator is not ready on this build. Audio will not be recorded for this test.':!row.allowed?'Allow microphone access to test the input.':'The test shows input level only; audio stays on the Mirror and is not stored.','hint'));
   const gain=row.gain||{};
   if(gain.available){const l=n('label','Microphone input gain');l.className='field';const input=n('input');input.type='range';input.min=0;input.max=100;input.step=1;input.value=gain.percent;input.disabled=!row.allowed;input.setAttribute('aria-label','Microphone input gain');const out=n('output',gain.percent+'%');input.oninput=()=>out.textContent=input.value+'%';const save=button('Save gain',()=>change('/owner/privacy/microphone/gain',{percent:Number(input.value)}));save.disabled=!row.allowed;l.append(input,out);card.append(l,save);}else card.append(n('p','Input gain is not exposed by the current audio configuration.','hint'));
  }
  const link=n('a','Manage services');link.href='#services';card.append(link);list.append(card);
 }
 root.querySelector('.view-head button').disabled=false;root.querySelector('.privacy-checked').textContent='Checked '+new Date().toLocaleTimeString()+'. Refresh to check again.';
}
export async function mount(options){({api,status,signin,withPassword}=options);root=document.getElementById('view-privacy');if(!root.dataset.mounted){const css=n('link');css.rel='stylesheet';css.href='/privacy.css';document.head.append(css);const head=n('header',undefined,'view-head');head.append(n('h1','Camera & microphone'),n('p','Choose whether registered services may use these sensors. Access is blocked until you allow it.','lede'),button('Refresh privacy status',read));const result=n('p','','privacy-result');result.setAttribute('role','status');root.append(head,result,n('p','','privacy-checked'),n('div',undefined,'privacy-list'));root.dataset.mounted='true';}await read();}
