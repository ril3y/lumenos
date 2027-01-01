"""Pure contracts for real previous-release upgrade qualification; no execution."""
import hashlib
import re
import stat

DROPINS={component:hashlib.sha256(('[Service]\nExecStart=\nExecStart=/etc/lumenos/update-dispatch '+component+'\n').encode()).hexdigest() for component in ('ui','os')}

def core(value):
    if not isinstance(value,str):raise ValueError('version string required')
    match=re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[A-Za-z0-9.]+)?',value)
    if not match:raise ValueError('canonical version required')
    return tuple(map(int,match.groups()))

def ran(unit):
    if not isinstance(unit,dict):return False
    try:
        return (int(unit.get('ExecMainStartTimestampMonotonic','0'))>0
                and bool(re.fullmatch(r'[0-9a-f]{32}',unit.get('InvocationID',''))))
    except (TypeError,ValueError):return False

def executed(unit):
    return ran(unit) and unit.get('Result')=='success' and unit.get('ExecMainStatus')=='0'

def unhealthy_judged(unit,policy,document,block,booted):
    if not all(isinstance(v,dict) for v in (unit,policy,document,block)):return False
    return (ran(unit) and unit.get('ExecMainStatus') in ('1','2')
            and policy.get('Result')!='success' and block.get('trial')==booted
            and block.get('active')!=booted
            and document.get('result') in ('unhealthy','reboot-refused','unhealthy-reboot-refused')
            and any(word in str(document.get('last_error','')).lower() for word in ('policy','safeguard')))

def regular(fact,mode):
    if not isinstance(fact,dict):return False
    try:
        bits=int(fact['mode'],8)
        return (fact.get('exists') is True and stat.S_ISREG(bits) and stat.S_IMODE(bits)==mode
                and fact['uid']==0 and fact.get('nlink')==1 and fact.get('size',0)>0
                and bool(re.fullmatch(r'[0-9a-f]{64}',fact.get('sha256',''))))
    except (KeyError,ValueError,TypeError):return False

def policy_ok(snapshot,expected):
    if not isinstance(snapshot,dict) or not isinstance(expected,str):return False
    target=snapshot.get('target',{});dropins=snapshot.get('dropins',{})
    if not isinstance(dropins,dict):return False
    return (executed(snapshot.get('unit',{})) and regular(target,0o755) and target['sha256']==expected
            and all(regular(dropins.get(c,{}),0o644) and dropins[c]['sha256']==digest for c,digest in DROPINS.items()))

def judged(unit,block,booted,slot):
    return isinstance(block,dict) and executed(unit) and booted==slot and block.get('active')==slot and block.get('trial') is None

# A phase is not evidence merely because QEMU returned. These predicates consume
# bounded parsed records and never query a unit, clock, filesystem or network.
UUID=re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
HEX32=re.compile(r'[0-9a-f]{32}')
REQUIRED={
    'seed':('upgrade-previous-policy-produced-by-unit','upgrade-real-previous-boot'),
    'install':('upgrade-previous-etc-still-installed','settings-automatic-save','settings-developer-save',
               'developer-settings-effective','os-check-developer','developer-floor-persisted','os-offer'),
    'trial':('privileged-tools','trial-boot-committed','upgrade-next-policy-preserves-previous','upgrade-next-trial-actually-judged'),
    'rollback':('upgrade-old-root-policy-after-rollback','upgrade-old-root-trial-judged'),
    'committed-foreign':('privileged-tools','upgrade-committed-policy-refused-without-reboot')}
REPLAY=('replay-floor-carried-to-slot-b','replay-lower-refused','replay-equal-different-refused')
REQUIRED['trial']=(*REQUIRED['trial'],*REPLAY)
for _phase in REQUIRED:REQUIRED[_phase]=('failed-units-checked',*REQUIRED[_phase],*(() if _phase=='install' else ('failed-units-final-check',)))


def number(value):
    import math
    return type(value) in (int,float) and 0<=value<=2**53 and math.isfinite(value)


def done_ok(value,phase,boot_id):
    return (isinstance(value,dict) and set(value)=={'phase','boot_id','time'}
            and value['phase']==phase and value['boot_id']==boot_id and number(value['time']))


def marker_ok(value,environment,after):
    if not all(isinstance(v,dict) for v in (value,environment,after)):return False
    try:
        if set(value)!={'schema','phase','mode','op','step','job','owner_reply','owner_uid','boot','time','monotonic'}:return False
        if value['schema']!=2 or type(value['schema']) is not int or value['phase']!='install' or value['mode']!='owner' or value['op']!='os-install' or value['step']!='os-install-developer':return False
        boot=value['boot'];env_boot=environment['boot'];job=value['job'];reply=value['owner_reply'];peer=reply['peer']
        uid=environment['control_identity']['uid'];mirror=environment['mirror_identity']['uid']
        if type(uid)is not int or not 0<uid<2**32 or uid==mirror or any(type(v)is not int or v!=uid for v in (value['owner_uid'],peer['uid'],peer['euid'])):return False
        if not UUID.fullmatch(env_boot['boot_id']) or boot['boot_id']!=env_boot['boot_id'] or boot['slot']!='a' or env_boot['slot']!='a':return False
        fields={'id','op','boot','phase','requested_at','requested_mono','finished_at','outcome'}
        if set(job)!=fields or not HEX32.fullmatch(job['id']) or job['op']!='os-install' or job['boot']!=boot['boot_id'] or job['phase'] not in ('queued','running') or job['finished_at'] is not None or job['outcome'] is not None:return False
        if reply.get('ok') is not True or reply['result']['job']!=job:return False
        if not all(number(v) for v in (job['requested_at'],job['requested_mono'],value['time'],value['monotonic'])):return False
        if not 0<=value['monotonic']-job['requested_mono']<=60:return False
        uptime=float(boot['uptime'])
        if not number(uptime) or not 0<=value['monotonic']-uptime<=60:return False
        if after.get('active')!='a' or after.get('trial')!='b' or after.get('tries_left')!=3:return False
        return True
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):return False


def qualify_phase(entry,upgrade,foreign=False,fresh=False):
    errors=[]
    def need(ok,reason):
        if not ok:errors.append(reason)
    if not isinstance(entry,dict) or not isinstance(upgrade,dict):return {'pass':False,'errors':['missing phase/upgrade record']}
    phase=entry.get('phase');need(phase in REQUIRED,'unknown phase')
    if phase not in REQUIRED:return {'pass':False,'errors':errors}
    qemu=entry.get('qemu',{});need(isinstance(qemu,dict) and type(qemu.get('exit')) is int and qemu.get('exit')==0 and qemu.get('timed_out') is False,'QEMU failed/timed out or missing result')
    need(entry.get('driver_crash') is False,'driver crash or missing crash flag')
    need(entry.get('evidence_errors')=={},'missing/malformed/truncated evidence')
    summary=entry.get('summary');need(isinstance(summary,list) and 0<len(summary)<=1024,'missing/empty summary')
    if not isinstance(summary,list) or not summary or len(summary)>1024:return {'pass':False,'errors':errors}
    rows={}
    for row in summary:
        if not isinstance(row,dict):need(False,'malformed summary row');continue
        step=row.get('step');need(isinstance(step,str) and 0<len(step)<=160,'invalid summary step')
        need(row.get('verdict') in ('pass','info','SKIP','UNQUALIFIED'),'FAIL/unknown summary verdict')
        need(row.get('mode') in (None,'owner') and not (isinstance(step,str) and step.endswith('-unit-direct')),'non-owner/direct-unit fallback')
        if isinstance(step,str):rows.setdefault(step,[]).append(row)
    required=REQUIRED[phase]
    if fresh and phase=='install':required=tuple('fresh-policy-produced-by-unit' if step=='upgrade-previous-etc-still-installed' else step for step in required)
    if fresh and phase=='trial':required=tuple(step for step in required if step not in ('upgrade-next-policy-preserves-previous','upgrade-next-trial-actually-judged'))+('fresh-policy-after-trial',)
    if phase=='trial' and foreign:required=('failed-units-checked','privileged-tools','upgrade-foreign-policy-refused-and-trial-judged','failed-units-final-check')
    for step in required:need(len(rows.get(step,[]))==1 and rows[step][0].get('verdict')=='pass','missing/non-PASS critical row: '+step)
    for step in ('os-check-developer','os-offer') if phase=='install' else ():
        need(len(rows.get(step,[]))==1 and rows[step][0].get('mode')=='owner','critical step is not owner mode: '+step)
    env=entry.get('environment');env_boot=env.get('boot',{}) if isinstance(env,dict) else {}
    if not isinstance(env_boot,dict):env_boot={}
    fixture=env.get('fixture') if isinstance(env,dict) else {}
    if not isinstance(fixture,dict):fixture={}
    if phase == 'trial' and 'networks_seed' in upgrade:
        checks = rows.get('networks-helper-after-upgrade', [])
        detail = checks[0].get('detail') if len(checks) == 1 else None
        facts = detail.get('facts') if isinstance(detail, dict) else None
        seed = upgrade['networks_seed']
        identity = env.get('control_identity') if isinstance(env, dict) else None
        need(isinstance(facts, dict) and checks[0].get('verdict') == 'pass'
             and isinstance(identity, dict) and type(facts.get('uid')) is int
             and 0 < facts['uid'] == identity.get('uid')
             and isinstance(seed, str) and re.fullmatch('[0-9a-f]{64}', seed)
             and facts.get('seed_sha256') == facts.get('restored_sha256') == seed
             and isinstance(facts.get('added_sha256'), str)
             and re.fullmatch('[0-9a-f]{64}', facts['added_sha256'])
             and facts['added_sha256'] == facts.get('previous_sha256') != seed,
             'missing or invalid networks helper evidence')
    table=fixture.get('failed_unit_policy')
    virtual=table.get('virtual',{}) if isinstance(table,dict) else {}
    for row in summary:
        if isinstance(row,dict) and row.get('verdict')=='UNQUALIFIED':
            detail=row.get('detail') or {};unit=detail.get('unit') if isinstance(detail,dict) else None
            need(isinstance(virtual,dict) and unit in virtual and detail.get('reason')==virtual[unit] and unit not in ('lumenos-update-policy.service','lumenos-boot-ok.service'),'unqualified failure has no exact virtual reason')
    boot_id=env_boot.get('boot_id');slot={'seed':'a','install':'a','trial':'b','rollback':'a','committed-foreign':'b'}[phase]
    need(isinstance(boot_id,str) and UUID.fullmatch(boot_id) is not None and env_boot.get('slot')==slot,'missing/fresh-boot identity')
    need(isinstance(entry.get('boot_script'),dict) and entry['boot_script'].get('slot')==slot,'wrong boot-script slot')
    control=entry.get('control_after_poweroff')
    after=control.get('state',{}) if isinstance(control,dict) else {}
    need(isinstance(after,dict),'missing control state')
    if not isinstance(after,dict):after={}
    if phase=='install':
        need(marker_ok(entry.get('install_marker'),env,after),'invalid/stale/non-owner install marker or trial control')
        need(entry.get('install_in_flight') is True,'missing install marker file')
        if entry.get('driver_done') is True:
            need(done_ok(entry.get('done'),phase,boot_id),'malformed install done record')
            need(len(rows.get('failed-units-final-check',[]))==1 and rows['failed-units-final-check'][0].get('verdict')=='pass','completed install lacks final failed-unit check')
            need(len(rows.get('os-install-developer',[]))==1 and rows['os-install-developer'][0].get('verdict')=='pass' and rows['os-install-developer'][0].get('mode')=='owner','completed install lacks owner install PASS')
        else:need(entry.get('driver_done') is False and entry.get('done') is None,'invalid missing-done install state')
    else:
        need(entry.get('driver_done') is True and done_ok(entry.get('done'),phase,boot_id),'missing/invalid phase done record')
        if phase=='trial' and foreign:need(after.get('active')=='a' and after.get('trial')=='b','foreign-policy trial not left uncommitted')
        else:need(after.get('active')==slot and after.get('trial') is None,'phase control was not committed/normal')
    expected=upgrade.get('previous_dispatch_sha256')
    need(isinstance(expected,str) and re.fullmatch('[0-9a-f]{64}',expected) is not None,'missing baseline guard pin')
    policy_step={'seed':'upgrade-previous-policy-produced-by-unit','install':'upgrade-previous-etc-still-installed',
                 'trial':'upgrade-next-policy-preserves-previous','rollback':'upgrade-old-root-policy-after-rollback','committed-foreign':None}[phase]
    if fresh:policy_step={'install':'fresh-policy-produced-by-unit','trial':'fresh-policy-after-trial'}.get(phase)
    if not(phase=='trial' and foreign) and phase!='committed-foreign':
        detail=(rows.get(policy_step) or [{}])[0].get('detail',{})
        need(policy_ok(detail,expected),'critical policy facts do not qualify')
        if phase=='seed':need(isinstance(detail,dict) and isinstance(detail.get('source'),dict) and detail['source'].get('sha256')==expected,'seed source is not actual baseline')
    return {'pass':not errors,'errors':errors}


def qualify_upgrade(entries,upgrade,foreign=False):
    phases=('seed','install','trial','committed-foreign') if foreign=='committed' else ('seed','install','trial') if foreign is True else ('seed','install','trial','rollback')
    if not isinstance(entries,list) or [e.get('phase') if isinstance(e,dict) else None for e in entries]!=list(phases):
        return {'pass':False,'errors':['missing/duplicate/out-of-order phases'],'phases':[]}
    results=[qualify_phase(entry,upgrade,foreign is True) for entry in entries]
    return aggregate_phases(entries,results)


def failed_unit_classification(names,policy,case,phase):
    if not isinstance(names,list) or not isinstance(policy,dict):return {'valid':False,'unexpected':['invalid failed-unit evidence'],'virtual':{},'negative':{}}
    virtual=policy.get('virtual',{});cases=policy.get('negative',{})
    if not isinstance(cases,dict) or not isinstance(cases.get(case,{}),dict):return {'valid':False,'unexpected':['invalid failed-unit cases'],'virtual':{},'negative':{}}
    negative=cases.get(case,{}).get(phase,{})
    protected={'lumenos-update-policy.service','lumenos-boot-ok.service'}
    if (not isinstance(virtual,dict) or not isinstance(negative,dict) or protected.intersection(virtual)
            or any(not isinstance(k,str) or '*' in k or not isinstance(v,str) or not v for table in (virtual,negative) for k,v in table.items())):
        return {'valid':False,'unexpected':['invalid failed-unit allow-list'],'virtual':{},'negative':{}}
    if any(not isinstance(name,str) or not name for name in names):return {'valid':False,'unexpected':['invalid failed unit name'],'virtual':{},'negative':{}}
    return {'valid':True,'unexpected':sorted(set(names)-set(virtual)-set(negative)),
            'virtual':{name:virtual[name] for name in names if name in virtual},
            'negative':{name:negative[name] for name in names if name in negative}}


def owner_policy_reason(reply):
    if not isinstance(reply,dict) or reply.get('ok') is not True:return False
    try:
        view=reply['result']['os']
        return view.get('reason')=='update_policy_failed' and view.get('state') in ('failed','restart-needed')
    except (KeyError,AttributeError,TypeError):return False


def poison_matches(snapshot,poison,expected):
    return (isinstance(snapshot,dict) and isinstance(poison,dict) and poison.get('fixture') in ('policy-foreign','policy-foreign-committed')
            and poison.get('before')==expected and poison.get('after')!=expected
            and isinstance(poison.get('after'),str) and re.fullmatch('[0-9a-f]{64}',poison['after']) is not None
            and regular(snapshot.get('target'),0o755) and snapshot['target']['sha256']==poison['after'])


def foreign_trial_ok(snapshot,unit,document,block,booted,reply,poison,expected):
    try:
        view=reply['result']['os']
        return (unhealthy_judged(unit,snapshot['unit'],document,block,booted)
                and owner_policy_reason(reply) and poison_matches(snapshot,poison,expected)
                and view.get('state')=='restart-needed')
    except (KeyError,TypeError,AttributeError):return False


def committed_foreign_ok(snapshot,unit,document,reply,poison,expected,before,after,observations,masks,seconds):
    try:
        state=after['state'];view=reply['result']['os']
        if not (ran(unit) and unit.get('ExecMainStatus') in ('1','2') and snapshot['unit'].get('Result')!='success'
                and document.get('phase')=='failed' and document.get('result')=='unhealthy'
                and state.get('active')=='b' and state.get('trial') is None and before==after
                and owner_policy_reason(reply) and view.get('state')=='failed'
                and poison_matches(snapshot,poison,expected) and number(seconds) and seconds>=5
                and isinstance(observations,list) and len(observations)>=10
                and set(masks)=={'reboot.target','systemd-reboot.service'} and all(v.get('LoadState')=='loaded' for v in masks.values())):return False
        return all(row['control']==before and row['jobs'].get('rc')==0
                   and not any(name in row['jobs'].get('out','') for name in ('reboot.target','systemd-reboot.service','shutdown.target','final.target')) for row in observations)
    except (KeyError,TypeError,AttributeError):return False


def rollback_owner_ok(reply,version):
    try:return reply.get('ok') is True and reply['result']['os'].get('state')=='committed' and reply['result']['os'].get('installed')==version
    except (KeyError,TypeError,AttributeError):return False


def aggregate_phases(entries,results):
    errors=[str(entry.get('phase'))+': '+reason for entry,result in zip(entries,results) for reason in result['errors']]
    return {'pass':all(result['pass'] for result in results),'errors':errors,'phases':results}


def qualify_fresh(entries,guard):
    if not isinstance(entries,list) or [e.get('phase') if isinstance(e,dict) else None for e in entries]!=['install','trial']:
        return {'pass':False,'errors':['missing/duplicate/out-of-order fresh phases'],'phases':[]}
    results=[qualify_phase(entry,{'previous_dispatch_sha256':guard},fresh=True) for entry in entries]
    value=aggregate_phases(entries,results);value['scope']='fresh-root owner-unit install/trial; not physical/stable qualification'
    return value


def qualify_diagnostic(entries,phase):
    if not isinstance(entries,list) or len(entries)!=1 or not isinstance(entries[0],dict):return {'pass':False,'errors':['missing diagnostic boot'],'phases':[]}
    entry=entries[0];errors=[];summary=entry.get('summary');qemu=entry.get('qemu');env=entry.get('environment')
    if not isinstance(qemu,dict) or not isinstance(env,dict):return {'pass':False,'errors':['malformed diagnostic evidence']}
    boot=env.get('boot')
    if not all(isinstance(value,dict) for value in (entry,qemu,env,boot)):return {'pass':False,'errors':['malformed diagnostic evidence']}
    expected='probe' if phase=='probe' else 'trial'
    if entry.get('phase')!=expected:errors.append('wrong diagnostic phase')
    if type(qemu.get('exit')) is not int or qemu.get('exit')!=0 or qemu.get('timed_out') is not False:errors.append('QEMU failed/timed out')
    if entry.get('driver_crash') is not False or entry.get('evidence_errors')!={}:errors.append('crashed/malformed evidence')
    if entry.get('driver_done') is not True or not done_ok(entry.get('done'),expected,boot.get('boot_id')):errors.append('missing diagnostic done')
    if not isinstance(summary,list) or not summary:errors.append('missing diagnostic summary')
    else:
        for row in summary:
            if not isinstance(row,dict) or row.get('verdict') not in ('pass','info','SKIP','UNQUALIFIED') or row.get('mode') not in (None,'owner'):errors.append('failed/non-owner diagnostic row')
        for step in ('failed-units-checked','failed-units-final-check'):
            if sum(isinstance(row,dict) and row.get('step')==step and row.get('verdict')=='pass' for row in summary)!=1:errors.append('missing diagnostic '+step)
    return {'pass':not errors,'errors':errors,'scope':'diagnostic/self-test completion only; not a full owner upgrade qualification'}
