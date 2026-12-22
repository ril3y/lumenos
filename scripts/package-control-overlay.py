#!/usr/bin/python3
"""Package a verified offline control overlay; never installs it on the host."""
import argparse,hashlib,importlib.util,io,json,os,stat,tarfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def pack(root,output,*,validate=True):
 root=Path(root).resolve(strict=True);output=Path(output)
 if root in output.resolve().parents:raise ValueError('archive must be outside overlay')
 records=None
 if validate:
  spec=importlib.util.spec_from_file_location('control_image',ROOT/'image/prepare-control.py');image=importlib.util.module_from_spec(spec);spec.loader.exec_module(image)
  image.validate(root,owner=os.getuid())
  receipt=json.loads((root/image.RECEIPT).read_text());records=receipt['files']
  names=set(records)|set(receipt['symlinks'])|{image.RECEIPT}
  expected=names|{str(parent)for name in names for parent in Path(name).parents if str(parent)!='.'}
  if {p.relative_to(root).as_posix()for p in root.rglob('*')}!=expected:raise ValueError('overlay contains unlisted paths')
 # Enumerate children only. Adding root as '.' can chmod the host's / at extraction.
 with output.open('xb')as destination:
  try:
   with tarfile.open(fileobj=destination,mode='w',format=tarfile.USTAR_FORMAT)as archive:
    for path in sorted(root.rglob('*')):
     name=path.relative_to(root).as_posix();s=path.lstat()
     if name in ('.','./')or name.startswith('/')or '..'in Path(name).parts:raise ValueError('unsafe archive name')
     info=archive.gettarinfo(str(path),arcname=name);info.uid=info.gid=0;info.uname=info.gname='';info.mtime=0
     if stat.S_ISDIR(s.st_mode):info.mode=0o755;archive.addfile(info)
     elif stat.S_ISLNK(s.st_mode):archive.addfile(info)
     elif stat.S_ISREG(s.st_mode):
      if s.st_mode&0o022 or s.st_nlink!=1:raise ValueError('untrusted archive file')
      data=path.read_bytes()
      if records is not None and name in records and hashlib.sha256(data).hexdigest()!=records[name]['sha256']:raise ValueError('archive input changed')
      info.size=len(data);archive.addfile(info,io.BytesIO(data))
     else:raise ValueError('unsupported archive entry')
   destination.flush();os.fsync(destination.fileno())
   if validate:image.validate(root,owner=os.getuid())
  except BaseException:output.unlink();raise
 return {'bytes':output.stat().st_size,'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}
if __name__=='__main__':
 import json
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True,type=Path);p.add_argument('--output',required=True,type=Path);a=p.parse_args();print(json.dumps(pack(a.root,a.output),sort_keys=True))
