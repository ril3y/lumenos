#!/usr/bin/python3
"""Build the small ARM64 PAM helper offline; never execute target code or install.
Inputs are the image's PAM library and ABI headers. Output must be a NEW dir.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess

REPO=Path(__file__).resolve().parents[1]
SOURCE=REPO/'services/lumenos-control/server/pam-helper.c'
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def elf(path):
    path=Path(path);raw=path.read_bytes()
    if not(20<len(raw)<=512*1024 and raw[:6]==b'\x7fELF\x02\x01'and struct.unpack_from('<H',raw,16)[0]==3 and struct.unpack_from('<H',raw,18)[0]==183):raise ValueError('ARM64 PIE helper required')
    tool=shutil.which('readelf')or shutil.which('aarch64-linux-gnu-readelf')
    if not tool:raise ValueError('readelf required')
    dynamic=subprocess.check_output([tool,'-d',str(path)],text=True)
    needed=sorted(line.split('[',1)[1].split(']',1)[0]for line in dynamic.splitlines()if '(NEEDED)'in line)
    if needed!=['libc.so.6','libpam.so.0']:raise ValueError('unexpected helper dependencies')
    program=subprocess.check_output([tool,'-l',str(path)],text=True)
    if '/lib/ld-linux-aarch64.so.1'not in program:raise ValueError('helper interpreter differs')
    return needed

def validate_dist(directory):
    directory=Path(directory);record=json.loads((directory/'helper-build.json').read_text())
    binary=directory/'lumenos-control-pam'
    if record.get('schema')!=1 or record.get('source_sha256')!=sha(SOURCE)or record.get('sha256')!=sha(binary)or record.get('bytes')!=binary.stat().st_size or record.get('target_elf_executed')is not False:raise ValueError('helper build receipt differs')
    if record.get('needed')!=elf(binary):raise ValueError('helper ABI receipt differs')
    return record

def build(output,lib_dir,headers,compiler='aarch64-linux-gnu-gcc'):
    output=Path(output);lib_dir=Path(lib_dir);headers=Path(headers)
    cc=shutil.which(compiler)
    if not cc:raise ValueError('ARM64 compiler required')
    candidates=list(lib_dir.glob('libpam.so.0.*'))
    if len(candidates)!=1:raise ValueError('one image PAM library required')
    payloads={Path('src/pam-helper.c'):SOURCE.read_bytes(),Path('lib/libpam.so.0'):candidates[0].read_bytes()}
    for name in ('pam_appl.h','_pam_types.h'):payloads[Path('include/security')/name]=(headers/name).read_bytes()
    output.mkdir(mode=0o700)
    try:
        for name,data in payloads.items():
            path=output/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        binary=output/'lumenos-control-pam'
        command=[cc,'-Wall','-Wextra','-Werror','-O2','-fPIE','-pie','-Wl,-z,relro,-z,now','-I'+str(output/'include'),str(output/'src/pam-helper.c'),str(output/'lib/libpam.so.0'),'-Wl,-rpath-link,'+str(lib_dir),'-o',str(binary)]
        subprocess.run(command,check=True,env={'PATH':os.defpath,'LANG':'C','SOURCE_DATE_EPOCH':'0'},capture_output=True)
        record={'schema':1,'source_sha256':sha(output/'src/pam-helper.c'),'bytes':binary.stat().st_size,'sha256':sha(binary),'needed':elf(binary),'compiler':subprocess.check_output([cc,'--version'],text=True).splitlines()[0],
                'compiler_sha256':sha(Path(cc).resolve()),'inputs':{str(name):hashlib.sha256(data).hexdigest()for name,data in payloads.items()},'command':command,'target_elf_executed':False}
        (output/'helper-build.json').write_text(json.dumps(record,sort_keys=True,indent=2)+'\n');validate_dist(output);return record
    except BaseException:shutil.rmtree(output);raise
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output');p.add_argument('--lib-dir');p.add_argument('--headers',default='/usr/include/security');p.add_argument('--compiler',default='aarch64-linux-gnu-gcc');p.add_argument('--verify-dist');a=p.parse_args()
    if a.verify_dist:print(json.dumps(validate_dist(a.verify_dist),sort_keys=True))
    else:
        if not a.output or not a.lib_dir:p.error('--output and --lib-dir required')
        print(json.dumps(build(a.output,a.lib_dir,a.headers,a.compiler),sort_keys=True))
