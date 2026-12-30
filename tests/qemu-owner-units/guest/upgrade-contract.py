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
