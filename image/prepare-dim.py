#!/usr/bin/env python3
"""Package canonical dim sources into a staged image, without running services."""
import argparse
import hashlib
import json
from pathlib import Path

REPO=Path(__file__).resolve().parents[1]
FILES={
    'opt/lumenos/dim/lumenos-dim.py':('lumenos-dim.py',0o755),
    'opt/lumenos/dim/lumenos-presence-cam.py':('lumenos-presence-cam.py',0o755),
    'etc/lumenos/dim.conf':('dim.conf',0o644),
    'etc/systemd/system/lumenos-dim.service':('lumenos-dim.service',0o644),
    'etc/systemd/system/lumenos-presence-cam.service':('lumenos-presence-cam.service',0o644),
}


def install(root):
    root=Path(root).resolve(strict=True)
    if root==Path('/'):raise ValueError('staged image root required')
    records={}
    for name,(source,mode)in FILES.items():
        target=root/name
        for parent in reversed(target.parent.relative_to(root).parents):
            if (root/parent).is_symlink():raise ValueError('dim destination has symlink parent')
        if target.parent.is_symlink() or target.is_symlink():raise ValueError('dim destination symlink')
        target.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
        data=(REPO/'services/lumenos-dim'/source).read_bytes()
        target.write_bytes(data);target.chmod(mode)
        records[name]={'source':'services/lumenos-dim/'+source,'bytes':len(data),
                       'sha256':hashlib.sha256(data).hexdigest(),'mode':mode}
    return {'schema':1,'state':'installed-prototype-gated','files':records,
            'hardware_qualified':False,'unit_boot_links':False,
            'default_activation':'skipped-unless-prototype-marker',
            'scope':'packaged only; no camera/backlight/service operations'}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,required=True);p.add_argument('--receipt',type=Path,required=True)
    args=p.parse_args()
    args.receipt.write_text(json.dumps(install(args.root),sort_keys=True,indent=2)+'\n')
