#!/usr/bin/env python3
"""Install the inert GC520 component into a staged root; never execute target code."""
import argparse, hashlib, json, os, stat
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
ID='lumenos-gc520'; VERSION='0.1.0'; PREFIX='opt/lumenos/gc520/'+VERSION
ELFS={'lib/liblumenos-gc520.so.1':0o644,'libexec/lumenos-gc520-player':0o755,'bin/lumenos-gc520-play':0o755}
STATIC={'include/lumenos-gc520.h':'include/lumenos-gc520.h','share/licenses/LICENSE':'LICENSE','share/licenses/NOTICE':'NOTICE','share/licenses/GPL-2.0-only.txt':'licenses/GPL-2.0-only.txt','share/licenses/Linux-syscall-note.txt':'licenses/Linux-syscall-note.txt'}
STATIC.update({
 'share/licenses/THIRD-PARTY.txt':'licenses/THIRD-PARTY.txt',
 'share/licenses/LGPL-2.1.txt':'licenses/LGPL-2.1.txt',
 'share/licenses/glibc-copyright.txt':'licenses/glibc-copyright.txt'})
FILES={**ELFS,**{p:0o644 for p in STATIC}}
POLICY={'schema':1,'id':ID,'version':VERSION,'abi':1,'prefix':'/'+PREFIX,'architecture':'arm64','default_enabled':False,'autoplay':False,'hardware_qualified':False,'target_ELF_executed':False,'producer':'source-cross-build-v1','scope':'fixed-profile linear NV12 1080x1920 BT601-limited 60/1 -> XR24 1920x1080 CCW; local AnnexB prototype'}
def canonical(v):return json.dumps(v,sort_keys=True,separators=(',',':')).encode()
def digest(v):return hashlib.sha256(canonical(v)).hexdigest()
def regular(path,limit=8*1024**2):
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 with os.fdopen(fd,'rb') as f:
  s=os.fstat(f.fileno())
  if not stat.S_ISREG(s.st_mode) or not 0<s.st_size<=limit:raise ValueError('not bounded regular file: '+str(path))
  b=f.read(limit+1)
  if len(b)!=s.st_size:raise ValueError('input changed')
  return b

def source_files(repo=REPO):
 paths=['gc520-runtime/Makefile','gc520-runtime/build.py','gc520-runtime/exports.map','gc520-runtime/LICENSE','gc520-runtime/NOTICE','build/locks/gc520-sdk.json','scripts/prepare-gc520-sdk.py','image/prepare-gc520.py','image/audit-gc520-dependencies.py','image/required-gc520-packages.txt']
 for directory in ('include','src','qualified','protocols','licenses'):
  paths.extend(str(p.relative_to(repo)) for p in sorted((repo/'gc520-runtime'/directory).rglob('*')) if p.is_file() or p.is_symlink())
 return {p:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()} for p in paths for b in [regular(repo/p)]}

def validate_receipt(r,repo=REPO):
 if not isinstance(r,dict) or any(type(r.get(k)) is not type(v) or r.get(k)!=v for k,v in POLICY.items()):raise ValueError('GC520 receipt policy/identity')
 sources=source_files(repo)
 if r.get('source_files')!=sources or r.get('source_sha256')!=digest(sources):raise ValueError('GC520 source provenance differs')
 if r.get('sdk_lock_sha256')!=hashlib.sha256(regular(repo/'build/locks/gc520-sdk.json')).hexdigest():raise ValueError('GC520 SDK lock differs')
 if r.get('files',{}).keys()!=FILES.keys():raise ValueError('GC520 file inventory')
 for name,mode in FILES.items():
  x=r['files'][name]
  if x.get('mode')!=mode or type(x.get('bytes')) is not int or not 0<x['bytes']<=8*1024**2 or not isinstance(x.get('sha256'),str) or len(x['sha256'])!=64 or any(c not in '0123456789abcdef' for c in x['sha256']):raise ValueError('GC520 file metadata')
  if name in STATIC:
   b=regular(repo/'gc520-runtime'/STATIC[name])
   if x['bytes']!=len(b) or x['sha256']!=hashlib.sha256(b).hexdigest():raise ValueError('GC520 header/license differs')
 if r.get('build',{}).get('compiler')!='aarch64-linux-gnu-gcc' or r['build'].get('strict_link') is not True or r['build'].get('target_execution') is not False:raise ValueError('GC520 build contract')
 return r

def validate_packages(manifest):
 required={s.strip() for s in (REPO/'image/required-gc520-packages.txt').read_text().splitlines() if s.strip() and not s.startswith('#')}
 if manifest.get('target_architecture')!='arm64':raise ValueError('GC520 package architecture')
 records=manifest.get('packages',[])
 found={r.get('package') for r in records if r.get('architecture')=='arm64' and r.get('version')}
 if not required<=found:raise ValueError('GC520 runtime package closure missing')
 return manifest

def safe(root,name):
 p=Path(name)
 if p.is_absolute() or not p.parts or any(x in ('..','.') for x in p.parts):raise ValueError('GC520 unsafe destination')
 q=root
 for part in p.parts:
  q/=part
  if q!=root/p and q.exists() and not q.is_dir():raise ValueError('GC520 destination parent is not directory')
  if q.is_symlink():raise ValueError('GC520 symlink destination')
 return q

def check_payload(path,name,record):
 b=regular(path)
 if len(b)!=record['bytes'] or hashlib.sha256(b).hexdigest()!=record['sha256']:raise ValueError('GC520 payload bytes differ: '+name)
 if name in ELFS:
  if b[:6]!=b'\x7fELF\x02\x01' or int.from_bytes(b[18:20],'little')!=183 or int.from_bytes(b[16:18],'little')!=(2 if name.startswith('bin/') else 3):raise ValueError('GC520 ELF ABI')
 return b

def validate_root(root,r,repo=REPO,owner=0):
 root=Path(root).resolve(strict=True);validate_receipt(r,repo)
 if root==Path('/'):raise ValueError('staged root required')
 if regular(safe(root,PREFIX+'/component.json'))!=json.dumps(r,sort_keys=True,indent=2).encode()+b'\n':raise ValueError('GC520 installed/external receipt differs')
 receipt_stat=safe(root,PREFIX+'/component.json').stat()
 if receipt_stat.st_uid!=owner or receipt_stat.st_gid!=owner or stat.S_IMODE(receipt_stat.st_mode)!=0o644:raise ValueError('GC520 installed receipt ownership/mode')
 for name,mode in FILES.items():
  p=safe(root,PREFIX+'/'+name);check_payload(p,name,r['files'][name]);s=p.stat()
  if s.st_uid!=owner or s.st_gid!=owner or stat.S_IMODE(s.st_mode)!=mode:raise ValueError('GC520 ownership/mode')
 # Activation (the /etc enable marker) is an image-level decision checked by
 # check-image-profile.py media_activation(); a session receipt is per boot and
 # must never be baked into an image.
 p=root/'run/lumenos/gc520/session'
 if p.exists() or p.is_symlink():raise ValueError('generic image must not contain a session authorization')
 actual={str(p.relative_to(root/PREFIX)) for p in (root/PREFIX).rglob('*') if not p.is_dir() or p.is_symlink()}
 if actual!=set(FILES)|{'component.json'}:raise ValueError('GC520 unexpected installed content')
 ancestors=[root/Path(*Path(PREFIX).parts[:i]) for i in range(1,len(Path(PREFIX).parts))]
 for directory in [*ancestors,root/PREFIX,*[p for p in (root/PREFIX).rglob('*') if p.is_dir()]]:
  s=directory.stat()
  if s.st_uid!=owner or s.st_gid!=owner or stat.S_IMODE(s.st_mode)!=0o755:raise ValueError('GC520 directory ownership/mode')
 return r

def install(root,dist,repo=REPO):
 root=Path(root).resolve(strict=True);dist=Path(dist).resolve(strict=True)
 if root==Path('/'):raise ValueError('staged root required')
 r=json.loads(regular(dist/'gc520-build.json'));validate_receipt(r,repo)
 # Prevalidate ALL content and destinations before first mutation.
 payloads=[]
 if safe(root,PREFIX).exists():raise ValueError('GC520 prefix already exists')
 for p in ('run/lumenos/gc520/session',):
  q=safe(root,p)
  if q.exists():raise ValueError('generic image contains authorization')
 for name in FILES:payloads.append((safe(root,PREFIX+'/'+name),check_payload(safe(dist,'prefix/'+name),name,r['files'][name]),FILES[name]))
 for target,b,mode in payloads:
  target.parent.mkdir(parents=True,exist_ok=True,mode=0o755);target.write_bytes(b);target.chmod(mode)
 ancestors=[root/Path(*Path(PREFIX).parts[:i]) for i in range(1,len(Path(PREFIX).parts))]
 for p in [*ancestors,root/PREFIX,*[q for q in (root/PREFIX).rglob('*') if q.is_dir()]]:p.chmod(0o755)
 (root/PREFIX/'component.json').write_text(json.dumps(r,sort_keys=True,indent=2)+'\n');(root/PREFIX/'component.json').chmod(0o644)
 return validate_root(root,r,repo,owner=os.geteuid())
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--dist',type=Path,required=True);p.add_argument('--receipt',type=Path,required=True);a=p.parse_args()
 try:r=install(a.root,a.dist);a.receipt.write_text(json.dumps(r,sort_keys=True,indent=2)+'\n')
 except (ValueError,OSError,KeyError,TypeError) as e:raise SystemExit('GC520 REFUSED: '+str(e))
