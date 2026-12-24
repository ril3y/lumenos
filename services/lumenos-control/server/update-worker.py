#!/usr/bin/python3
"""Image-owned background update job; argv is fixed in the four systemd units."""
import importlib.util
import json
from pathlib import Path
import sys
spec=importlib.util.spec_from_file_location('worker_update_policy',Path(__file__).with_name('updates_policy.py'));P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)
if __name__=='__main__':
 try:
  P.S.require(len(sys.argv)==2 and sys.argv[1]in P.UNITS,'update_operation_invalid');ok=P.Controller().worker(sys.argv[1]);print(json.dumps({'event':('os'if sys.argv[1]in P.OS_OPS else 'ui')+'-update-finished','ok':ok}));sys.exit(0 if ok else 1)
 except (P.UpdateError,OSError):print('{"event":"update-unavailable"}');sys.exit(1)
