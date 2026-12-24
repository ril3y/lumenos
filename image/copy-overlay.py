#!/usr/bin/python3
"""Copy committed overlay files into a private image stage with canonical metadata.
Never reads checkout directory modes or untracked files. No target execution.
"""
import argparse
import os
from pathlib import Path
import stat
import subprocess

PREFIX='rootfs/overlay/'

def payloads(repo):
    result=[]
    raw=subprocess.check_output(['git','-C',str(repo),'ls-tree','-rz','HEAD','--','rootfs/overlay'])
    for row in raw.split(b'\0'):
        if not row:continue
        meta,name=row.split(b'\t',1);mode,kind,oid=meta.split()
        path=name.decode('utf-8')
        if kind!=b'blob'or mode not in (b'100644',b'100755')or not path.startswith(PREFIX):raise ValueError('ordinary committed overlay file required')
        rel=Path(path[len(PREFIX):])
        if rel.is_absolute()or '..'in rel.parts:raise ValueError('unsafe overlay path')
        data=subprocess.check_output(['git','-C',str(repo),'cat-file','blob',oid.decode('ascii')])
        result.append((rel,data,0o755 if mode==b'100755' else 0o644))
    if not result:raise ValueError('empty committed overlay')
    return result

def copy_overlay(repo,root,*,owner=0,group=0):
    root=Path(root)
    if root.is_symlink()or root.resolve()==Path('/')or not root.is_dir():raise ValueError('private image stage required')
    rows=payloads(repo)
    # Preflight every destination before changing any payload or metadata.
    for rel,_,_ in rows:
        current=root
        for part in rel.parts[:-1]:
            current/=part
            if os.path.lexists(current)and(current.is_symlink()or not current.is_dir()):raise ValueError('overlay destination parent refused')
        target=root/rel
        if os.path.lexists(target):
            st=target.lstat()
            if not stat.S_ISREG(st.st_mode)or st.st_nlink!=1:raise ValueError('overlay destination file refused')
    for rel,data,mode in rows:
        current=root
        for part in rel.parts[:-1]:
            current/=part
            current.mkdir(mode=0o755,exist_ok=True);os.chown(current,owner,group);current.chmod(0o755)
        fd=os.open(root/rel,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW|os.O_CLOEXEC,mode)
        try:
            view=memoryview(data)
            while view:
                n=os.write(fd,view)
                if n<=0:raise OSError('short overlay write')
                view=view[n:]
            os.fchown(fd,owner,group);os.fchmod(fd,mode)
        finally:os.close(fd)
    return len(rows)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);a=p.parse_args()
    print('Committed overlay files:',copy_overlay(Path(__file__).resolve().parents[1],a.root))
