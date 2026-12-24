#!/usr/bin/env python3
"""Extract hash-pinned SDK data without target installation/execution."""
import argparse,hashlib,json,os,platform,stat,subprocess,urllib.parse,urllib.request
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
LOCK=REPO/'build/locks/gc520-sdk.json'
def records(lock):
 if (lock.get('schema'),lock.get('id'))!=(1,'lumenos-gc520-sdk'):raise ValueError('SDK identity')
 rows=lock['packages'];seen=set()
 if len(lock.get('files_sha256',''))!=64 or type(lock.get('files_count')) is not int or lock['files_count']<=0:raise ValueError('SDK canonical file manifest missing')
 if not 1<=len(rows)<=128:raise ValueError('SDK record bound')
 for x in rows:
  key=(x['arch'],x['package']);url=urllib.parse.urlsplit(x['url']);name=Path(urllib.parse.unquote(url.path)).name
  if key in seen or x['arch'] not in ('arm64','amd64') or not name.endswith('.deb') or '/' in name or url.scheme!='https' or url.hostname not in ('deb.debian.org','security.debian.org','snapshot.debian.org') or url.query or url.fragment:raise ValueError('SDK path/architecture')
  if type(x['bytes']) is not int or not 0<x['bytes']<=128*1024**2 or len(x['sha256'])!=64 or any(c not in '0123456789abcdef' for c in x['sha256']):raise ValueError('SDK digest/size')
  seen.add(key)
 return rows

def verify(path,row):
 fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
 with os.fdopen(fd,'rb') as f:
  s=os.fstat(f.fileno())
  if not stat.S_ISREG(s.st_mode) or s.st_size!=row['bytes']:raise ValueError('SDK input not exact regular file')
  if hashlib.file_digest(f,'sha256').hexdigest()!=row['sha256']:raise ValueError('SDK input digest')

def extract(cache,out,download=False,lock_path=LOCK):
 lock=json.loads(Path(lock_path).read_text());rows=records(lock)
 cache=Path(cache).resolve();out=Path(out).resolve()
 if out==Path('/') or out.exists():raise ValueError('fresh SDK directory required')
 inputs=[]
 for row in rows:
  name=Path(urllib.parse.unquote(urllib.parse.urlsplit(row['url']).path)).name;path=cache/name
  if not path.exists() and download:
   cache.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.download')
   with urllib.request.urlopen(row['url'],timeout=60) as src,tmp.open('xb') as dst:
    count=0
    while b:=src.read(1024**2):
     count+=len(b)
     if count>row['bytes']:raise ValueError('SDK download size')
     dst.write(b)
   verify(tmp,row);tmp.replace(path)
  verify(path,row);inputs.append((row,path))
 # Verify every input before creating output. No maintainer scripts/chroot/binfmt.
 out.mkdir(parents=True)
 for row,path in inputs:
  target=out/('sysroot-'+row['arch']);target.mkdir(exist_ok=True)
  subprocess.run(['dpkg-deb','-x',str(path),str(target)],check=True,env={'PATH':os.defpath,'LANG':'C','LC_ALL':'C'},timeout=60)
 files={}
 for p in sorted(out.rglob('*')):
  if p.is_symlink():files[str(p.relative_to(out))]={'symlink':os.readlink(p)}
  elif p.is_file():files[str(p.relative_to(out))]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size}
 fingerprint=hashlib.sha256(json.dumps(files,sort_keys=True,separators=(',',':')).encode()).hexdigest()
 if fingerprint!=lock['files_sha256'] or len(files)!=lock['files_count']:raise ValueError('SDK canonical extracted files differ')
 receipt={'schema':1,'id':lock['id'],'lock_sha256':hashlib.sha256(Path(lock_path).read_bytes()).hexdigest(),'packages':rows,'files':files,'target_ELF_executed':False,'maintainer_scripts_executed':False}
 (out/'sdk.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n');return receipt
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cache',type=Path,required=True);p.add_argument('--directory',type=Path,required=True);p.add_argument('--download',action='store_true');a=p.parse_args()
 try:extract(a.cache,a.directory,a.download)
 except (OSError,ValueError,KeyError,subprocess.SubprocessError) as e:raise SystemExit('SDK REFUSED: '+str(e))
