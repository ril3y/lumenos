#!/usr/bin/python3
"""Install/validate the control component in an offline image root. No target runs.
Per-unit TLS/config/keys are deliberately absent; the service is condition-gated.
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile

REPO=Path(__file__).resolve().parents[1]
RECEIPT='usr/share/lumenos/control-component.json'
LINKS={'etc/systemd/system/timers.target.wants/lumenos-control-bootstrap.timer':'../lumenos-control-bootstrap.timer',
       'etc/systemd/system/timers.target.wants/lumenos-control.timer':'../lumenos-control.timer',
       'etc/systemd/system/sockets.target.wants/lumenos-control-auth.socket':'../lumenos-control-auth.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-service-control.socket':'../lumenos-service-control.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-control-updates.socket':'../lumenos-control-updates.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-control-privacy.socket':'../lumenos-control-privacy.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-control-camera.socket':'../lumenos-control-camera.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-control-networks.socket':'../lumenos-control-networks.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-control-ssh.socket':'../lumenos-control-ssh.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-control-voice.socket':'../lumenos-control-voice.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-control-apps.socket':'../lumenos-control-apps.socket',
       'etc/systemd/system/sockets.target.wants/lumenos-apps-admission.socket':'../lumenos-apps-admission.socket'}
# API 2: owner/agent API + /display feed. API 3 adds face delivery: GET /face on the Unix
# listener and face_tag in /display. API4 adds negotiated face schemas 1/2, pages and rules.
PLATFORM_API=4
SERVES_UI_API=[2,3,4]
FACE_FILES=('usr/local/lib/lumenos-control/face.py','usr/local/lib/lumenos-control/site/app.js','usr/local/lib/lumenos-control/site/face-model.js')
def face_schemas(path):
    """Read the explicit source capability without importing/starting target code.
    The declaration is bound into the receipt; delivery behavior is replayed in tests.
    Missing, computed, duplicate, boolean or partial declarations fail closed.
    """
    try:
        tree=ast.parse(Path(path).read_bytes())
        declarations=[]
        for node in tree.body:
            targets=node.targets if isinstance(node,ast.Assign)else [node.target]if isinstance(node,ast.AnnAssign)else []
            if any(isinstance(target,ast.Name)and target.id=='FACE_SCHEMAS'for target in targets):
                declarations.append(ast.literal_eval(node.value))
        if len(declarations)!=1:raise ValueError('missing/duplicate capability')
        value=declarations[0]
        if not isinstance(value,(list,tuple))or list(value)!=[1,2]or any(type(n)is not int for n in value):raise ValueError('unsupported capability')
        return list(value)
    except (OSError,ValueError,TypeError,SyntaxError)as error:
        raise ValueError('control component source needs face schemas [1, 2]')from error

def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def digest(raw):return hashlib.sha256(raw).hexdigest()
def destination(root,name):
    path=root/name
    if Path(name).is_absolute()or '..'in Path(name).parts:raise ValueError('invalid component path')
    parent=root
    for part in Path(name).parts[:-1]:
        parent/=part
        if parent.is_symlink()or parent.exists()and not parent.is_dir():raise ValueError('control destination ancestor refused')
    if os.path.lexists(path):raise ValueError('control destination already exists: '+name)
    return path

def parents(root,path):
    current=root
    for part in path.relative_to(root).parts:
        current/=part
        if not current.exists():current.mkdir(mode=0o755)
        if current.is_symlink()or not current.is_dir()or current.stat().st_mode&0o022:raise ValueError('untrusted control destination directory')

def install(root,helper_dist):
    root=Path(root).resolve(strict=True)
    if root==Path('/')or not root.is_dir():raise ValueError('offline image root required')
    if (root/RECEIPT).exists():raise ValueError('control component already installed')
    face_capabilities=face_schemas(REPO/'services/lumenos-control/server/face.py')
    builder=module('control_helper_builder',REPO/'scripts/build-control-helper.py')
    build=builder.validate_dist(helper_dist)
    stage=module('control_source_stage',REPO/'services/lumenos-control/server/stage-control.py')
    with tempfile.TemporaryDirectory(prefix='.control-overlay-',dir=root.parent)as folder:
        overlay=Path(folder)/'overlay';stage.stage(overlay,Path(helper_dist)/'lumenos-control-pam')
        payloads={str(p.relative_to(overlay)):(p.read_bytes(),stat.S_IMODE(p.stat().st_mode))for p in overlay.rglob('*')if p.is_file()and p.name!='control-component.json'}
        for name in [*payloads,*LINKS,RECEIPT]:destination(root,name)
        records={name:{'bytes':len(raw),'sha256':digest(raw),'mode':mode}for name,(raw,mode)in payloads.items()}
        receipt={'schema':1,'id':'lumenos-control','state':'installed','platform_api':PLATFORM_API,'serves_ui_api':SERVES_UI_API,'face_schemas':face_capabilities,'files':records,'symlinks':LINKS,
                 'helper':build,'core_sha256':records['usr/local/lib/lumenos-control/contract.py']['sha256'],
                 'per_unit_config':'absent; root provisions TLS and explicit LAN origin before start','hardware_qualified':False}
        payloads[RECEIPT]=((json.dumps(receipt,indent=2,sort_keys=True)+'\n').encode(),0o644)
        created=[]
        try:
            for name,(raw,mode)in payloads.items():
                path=destination(root,name);parents(root,path.parent)
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode);created.append(path)
                try:
                    data=memoryview(raw)
                    while data:
                        n=os.write(fd,data)
                        if n<=0:raise OSError('short component write')
                        data=data[n:]
                    os.fchmod(fd,mode);os.fsync(fd)
                finally:os.close(fd)
            for name,target in LINKS.items():
                path=destination(root,name);parents(root,path.parent);path.symlink_to(target);created.append(path)
        except BaseException:
            for path in reversed(created):path.unlink(missing_ok=True)
            raise
    validate(root,receipt,owner=os.getuid());return receipt

def validate(root,receipt=None,*,owner=0):
    root=Path(root).resolve(strict=True)
    receipt_path=root/RECEIPT
    current=receipt_path
    while current!=root:
        try:s=current.lstat()
        except OSError as error:raise ValueError('control component receipt missing')from error
        if stat.S_ISLNK(s.st_mode)or s.st_uid!=owner or s.st_mode&0o022:raise ValueError('untrusted control receipt path')
        current=current.parent
    if not stat.S_ISREG(receipt_path.lstat().st_mode)or receipt_path.stat().st_nlink!=1 or receipt_path.stat().st_size>1024*1024:raise ValueError('control receipt geometry differs')
    if receipt is None:
        try:receipt=json.loads(receipt_path.read_text())
        except OSError as error:raise ValueError('control component receipt missing')from error
    if receipt.get('schema')!=1 or receipt.get('id')!='lumenos-control'or receipt.get('state')!='installed'or receipt.get('platform_api')!=PLATFORM_API or receipt.get('serves_ui_api')!=SERVES_UI_API or receipt.get('hardware_qualified')is not False:raise ValueError('control component identity differs (needs platform_api %r serving UI API %r)'%(PLATFORM_API,SERVES_UI_API))
    if receipt.get('face_schemas')!=[1,2]or any(type(n)is not int for n in receipt.get('face_schemas',[])):raise ValueError('control component face schemas differ')
    if json.loads((root/RECEIPT).read_text())!=receipt or receipt.get('symlinks')!=LINKS:raise ValueError('control component receipt differs')
    stage=module('control_expected_source',REPO/'services/lumenos-control/server/stage-control.py')
    expected={'usr/local/lib/lumenos-control/'+f for f in stage.FILES}|{'etc/systemd/system/'+f for f in stage.UNITS}|{'usr/share/lumenos/services/'+Path(f).name for f in stage.REGISTRY}|set(stage.PRIVACY_DROPINS)|{'usr/local/libexec/lumenos-control-pam','etc/pam.d/lumenos-control','usr/lib/sysusers.d/lumenos-control.conf','usr/lib/tmpfiles.d/lumenos-indicator.conf','usr/share/lumenos/apps/allowed_signers'}
    if set(receipt.get('files',{}))!=expected:raise ValueError('control component file set differs')
    if not set(FACE_FILES)<=expected:raise ValueError('control component lacks face delivery')
    for name,record in receipt['files'].items():
        path=root/name;current=path
        while current!=root:
            s=current.lstat()
            if stat.S_ISLNK(s.st_mode)or s.st_uid!=owner or s.st_mode&0o022:raise ValueError('untrusted control payload: '+name)
            current=current.parent
        s=path.lstat()
        if not stat.S_ISREG(s.st_mode)or s.st_nlink!=1 or s.st_size!=record['bytes']or stat.S_IMODE(s.st_mode)!=record['mode']or digest(path.read_bytes())!=record['sha256']:raise ValueError('control payload differs: '+name)
    face_schemas(root/'usr/local/lib/lumenos-control/face.py')
    for name,target in LINKS.items():
        path=root/name;current=path.parent
        while current!=root:
            s=current.lstat()
            if not stat.S_ISDIR(s.st_mode)or s.st_uid!=owner or s.st_mode&0o022:raise ValueError('untrusted activation directory')
            current=current.parent
        if path.lstat().st_uid!=owner:raise ValueError('untrusted activation link owner')
        if not path.is_symlink()or os.readlink(path)!=target:raise ValueError('control activation link differs')
    updater=root/'usr/local/sbin/lumenos-update'
    if os.path.lexists(updater):
        backend=json.loads((root/'usr/local/lib/lumenos-control/updates-backend.json').read_text())
        if updater.is_symlink()or not updater.is_file()or backend.get('bytes')!=updater.stat().st_size or backend.get('sha256')!=digest(updater.read_bytes()):raise ValueError('UI updater differs from the control backend pin')
    for name,key in (('usr/local/sbin/lumenos-os-update','updater'),('usr/local/sbin/lumenos-abctl','abctl'),('usr/local/lib/lumenos-update/os_delta.py','delta')):
        path=root/name
        if os.path.lexists(path):
            pinned=json.loads((root/'usr/local/lib/lumenos-control/updates-backend.json').read_text()).get('os',{}).get(key,{})
            if path.is_symlink()or not path.is_file()or pinned.get('bytes')!=path.stat().st_size or pinned.get('sha256')!=digest(path.read_bytes()):raise ValueError('OS updater differs from the control backend pin: '+name)
    helper=root/'usr/local/libexec/lumenos-control-pam';builder=module('control_helper_policy',REPO/'scripts/build-control-helper.py')
    if receipt['helper'].get('source_sha256')!=builder.sha(builder.SOURCE)or receipt['helper'].get('sha256')!=digest(helper.read_bytes())or receipt['helper'].get('needed')!=builder.elf(helper):raise ValueError('control helper provenance/ABI differs')
    if receipt['core_sha256']!=receipt['files']['usr/local/lib/lumenos-control/contract.py']['sha256']:raise ValueError('control core pin differs')
    return {'state':'installed','platform_api':PLATFORM_API,'serves_ui_api':list(SERVES_UI_API),'face_schemas':[1,2],'core_sha256':receipt['core_sha256'],'hardware_qualified':False}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--helper-dist',type=Path);p.add_argument('--receipt',type=Path);p.add_argument('--verify-only',action='store_true');a=p.parse_args()
    try:
        if a.verify_only:result=validate(a.root)
        else:
            if not a.helper_dist:p.error('--helper-dist required')
            result=install(a.root,a.helper_dist)
        if a.receipt:a.receipt.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
        print(json.dumps(result,sort_keys=True))
    except (OSError,ValueError,KeyError)as error:raise SystemExit('control image refused: '+str(error))
