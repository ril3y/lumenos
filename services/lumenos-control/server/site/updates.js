/* Owner UI for fixed root update jobs. No command, component or URL comes from this view. */
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
let api,status,signin,root,timer,busy=false;
const when=value=>typeof value==='number'?new Date(value*1000).toLocaleString():'Not checked yet';
const LABELS={'not-checked':'Not checked yet',available:'Update available','up-to-date':'Up to date',checking:'Checking the signed channel…',installing:'Installing and checking the display…',busy:'Another updater is running',interrupted:'Previous update interrupted','recovery-required':'An interrupted update needs recovery',failed:'Last update operation failed','rolled-back':'Update failed; previous UI restored','rollback-failed':'UI rollback needs attention','skip-known-bad':'This release failed earlier; waiting for a newer release'};
function message(error){return ({update_rate_limited:'Too many update requests. Wait one minute and try again.',update_busy:'An updater is already running. Wait for it to finish.',update_not_available:'No newer eligible UI release is available. Check again.',update_unavailable:'Update control is unavailable. Refresh before retrying.',update_command_failed:'The update was not confirmed. Refresh to check the installed version.'})[error.code]||'Could not confirm update status. Refresh before retrying.';}
function visible(){return root&&!root.hidden&&!document.getElementById('owner').hidden&&document.visibilityState==='visible';}
async function read({keepFeedback=false}={}){
 clearTimeout(timer);if(busy||!visible())return;busy=true;
 try{const value=await api('/owner/updates');render(value);if(!keepFeedback){const feedback=root.querySelector('.upd-feedback');feedback.textContent='';feedback.dataset.tone='info';}if(['checking','installing','busy'].includes(value.ui.state))timer=setTimeout(read,2000);}
 catch(error){if(error.status===401)signin(error.message);else{const n=root.querySelector('.upd-feedback');n.textContent=message(error);n.dataset.tone='error';root.querySelectorAll('.upd-body button').forEach(b=>b.disabled=true);}}
 finally{busy=false;const refresh=root.querySelector('[data-refresh]');if(refresh)refresh.disabled=false;}
}
async function request(op){
 if(busy)return;busy=true;clearTimeout(timer);root.querySelectorAll('button').forEach(n=>n.disabled=true);const feedback=root.querySelector('.upd-feedback');feedback.dataset.tone='info';feedback.textContent=op==='check'?'Requesting a signed-channel check…':'Requesting the latest signed UI update…';
 try{await api('/owner/updates/'+(op==='check'?'check-now':'install-now'),'POST',{});feedback.textContent='Request accepted. Checking progress…';}
 catch(error){if(error.status===401)signin(error.message);feedback.textContent=message(error);feedback.dataset.tone='error';status(message(error),'error');}
 finally{busy=false;await read({keepFeedback:true});}
}
function button(text,fn,cls='secondary'){const b=el('button',text,cls);b.type='button';b.onclick=fn;return b;}
function fact(label,value){const row=el('div');row.append(el('dt',label),el('dd',value??'Not available'));return row;}
function render(value){
 const ui=value.ui;const area=root.querySelector('.upd-body');area.replaceChildren();const card=el('article',undefined,'upd-panel');card.append(el('h2','Mirror display software'),el('p',LABELS[ui.state]||'Check the update status','upd-state'));
 const facts=el('dl',undefined,'facts');facts.append(fact('Installed',ui.installed),fact('Signed channel',ui.available),fact('Last checked',when(ui.last_check)),fact('Automatic install hours',ui.install_hours||'Any time'));card.append(facts);
 const channel=el('p',ui.channel,'upd-channel');card.append(channel);
 if(ui.available&&!ui.has_update&&ui.installed&&ui.available!==ui.installed)card.append(el('p','The signed channel has '+ui.available+'. This Mirror has '+ui.installed+'; it will not be downgraded.','hint'));
 card.append(el('p','Only signed UI releases are installed. Install now bypasses the time window and restarts the display; the page stays available. The updater checks health and attempts rollback on failure.','hint'));
 const actions=el('div',undefined,'actions');const check=button('Check now',()=>request('check'),ui.can_install?'secondary':'primary');check.disabled=!ui.can_check;
 const install=button(ui.state==='recovery-required'?'Finish recovery':'Install now',()=>request('install'),'primary');install.disabled=!ui.can_install;actions.append(check,install);card.append(actions);
 if(!ui.can_install)card.append(el('p',['checking','installing','busy'].includes(ui.state)?'Install stays disabled while an updater is running.':'Install stays disabled until a newer eligible release is checked.','hint'));
 area.append(card);
 const os=el('article',undefined,'upd-panel');os.append(el('h2','Operating system'),el('p','OS updates are not qualified on hardware yet.','upd-warning'),el('p',(value.os.slot?'Slot '+value.os.slot.toUpperCase():'Single-root or unknown layout')+' · '+(value.os.version||'Version not reported'),'hint'));
 const disabled=button('OS update unavailable',()=>{});disabled.disabled=true;os.append(disabled);area.append(os);
 const apps=el('article',undefined,'upd-panel');apps.append(el('h2','Apps'),el('p','App package updates will appear here when app installation is available.','hint'));area.append(apps);
}
export async function mount(options){
 ({api,status,signin}=options);root=document.getElementById('view-updates');
 if(!root.dataset.mounted){const css=el('link');css.rel='stylesheet';css.href='/updates.css';document.head.append(css);const header=el('header',undefined,'view-head');const refresh=button('Refresh status',read);refresh.dataset.refresh='';header.append(el('h1','Updates'),el('p','Check signed display updates and see what is installed.','lede'),refresh);const feedback=el('p','','upd-feedback');feedback.setAttribute('role','status');root.append(header,feedback,el('div',undefined,'upd-body'));root.dataset.mounted='true';}
 await read();
}
document.addEventListener('visibilitychange',()=>{if(!visible())clearTimeout(timer);else read();});
