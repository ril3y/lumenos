#!/usr/bin/python3
"""Read-only upgrade gate. Run NEW reviewed code before changing the installed files.
No aiohttp dependency, listener, PAM, device, service or account changes.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import stat
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('candidate_config',HERE/'config_policy.py');P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
def check(path,*,owner=0):
    path=Path(path)
    if not path.is_absolute():raise ValueError('absolute_config_required')
    fd=os.open('/',os.O_PATH|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        for part in path.parts[1:-1]:
            if part in ('.','..'):raise ValueError('config_path_invalid')
            child=os.open(part,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd);os.close(fd);fd=child
            s=os.fstat(fd)
            if s.st_uid not in (0,owner)or s.st_mode&0o022:raise ValueError('config_ancestor_untrusted')
        source=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
        try:
            s=os.fstat(source)
            if not stat.S_ISREG(s.st_mode)or s.st_uid!=owner or s.st_nlink!=1 or s.st_mode&0o022 or not 0<s.st_size<=65536:raise ValueError('config_file_untrusted')
            raw=os.read(source,65537);after=os.fstat(source)
            if len(raw)!=s.st_size or(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):raise ValueError('config_changed')
        finally:os.close(source)
    finally:os.close(fd)
    def pairs(rows):
        out={}
        for k,v in rows:
            if k in out:raise ValueError('duplicate_config_key')
            out[k]=v
        return out
    try:value=json.loads(raw,object_pairs_hook=pairs)
    except (UnicodeError,RecursionError):raise ValueError('invalid_config')from None
    P.validate(value)
    return {'ready':True,'checks':['config_shape','explicit_lan_networks','origin_port','absolute_paths'],'not_checked':['address_assigned','TLS_files','PAM','unit_sandbox'],'mutations':False}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--config',required=True,type=Path);a=p.parse_args()
    try:print(json.dumps(check(a.config),sort_keys=True))
    except (OSError,ValueError,TypeError)as error:
        code=str(error)if isinstance(error,ValueError)and str(error).replace('_','').isalnum()else 'config_precheck_refused'
        print(json.dumps({'ready':False,'error':code,'mutations':False}));raise SystemExit(1)
