#!/usr/bin/python3 -I
"""Persistent scheduled-update guard. Old updaters only check; capable ones enforce owner opt-in.

--install copies this image-owned guard and fixed ExecStart drop-ins into /etc's
persistent overlay. It refuses foreign contents and never changes update consent.
"""
import argparse
import ast
import fcntl
import os
from pathlib import PurePosixPath
import stat
import subprocess
import sys

CAPABILITY = 'lumenos-explicit-auto-v1'
TEMPLATE = '/usr/share/lumenos/update/update-dispatch'
TARGET = '/etc/lumenos/update-dispatch'
UPDATERS = {'ui': '/usr/local/sbin/lumenos-update', 'os': '/usr/local/sbin/lumenos-os-update'}
MAX_SOURCE = 1024 * 1024


class Refused(ValueError):
    pass


def require(ok, message):
    if not ok: raise Refused(message)


def stamp(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid, st.st_nlink,
            st.st_size, st.st_mtime_ns, st.st_ctime_ns)


class Files:
    def __init__(self, base=None, owner=0):
        self.base = os.open('/', os.O_PATH|os.O_DIRECTORY|os.O_CLOEXEC) if base is None else os.dup(base)
        self.owner = owner
        try: self.directory(self.base)
        except BaseException: self.close(); raise
    def close(self):
        if self.base is not None: os.close(self.base); self.base = None
    def directory(self, fd):
        st = os.fstat(fd)
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == self.owner and not st.st_mode&0o022,
                'scheduled policy directory is unsafe')
    def parent(self, path, create=False):
        p = PurePosixPath(path)
        require(p.is_absolute() and '..' not in p.parts and str(p)==path, 'scheduled policy path is invalid')
        fd = os.dup(self.base)
        try:
            for part in p.parts[1:-1]:
                try: child = os.open(part, os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC, dir_fd=fd)
                except FileNotFoundError:
                    if not create: raise
                    os.mkdir(part, 0o700, dir_fd=fd)
                    child = os.open(part, os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC, dir_fd=fd)
                    try:
                        sync = os.open('.', os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC, dir_fd=fd)
                        try: os.fsync(sync)
                        finally: os.close(sync)
                    except BaseException: os.close(child); raise
                try: self.directory(child)
                except BaseException: os.close(child); raise
                os.close(fd); fd = child
            return fd, p.name
        except BaseException: os.close(fd); raise
    def read_at(self, directory, leaf):
        pin = os.open(leaf, os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC, dir_fd=directory)
        try:
            info = os.fstat(pin)
            require(stat.S_ISREG(info.st_mode) and info.st_uid==self.owner and not info.st_mode&0o022
                    and info.st_nlink==1 and 0<info.st_size<=MAX_SOURCE, 'scheduled policy file is unsafe')
            fd = os.open('/proc/self/fd/'+str(pin), os.O_RDONLY|os.O_CLOEXEC)
            try:
                require(stamp(os.fstat(fd))==stamp(info), 'scheduled policy reopen changed')
                chunks=[]; left=info.st_size
                while left:
                    data=os.read(fd,min(left,65536)); require(data,'scheduled policy read was short')
                    chunks.append(data); left-=len(data)
                require(not os.read(fd,1) and stamp(os.fstat(fd))==stamp(info), 'scheduled policy file changed')
            finally: os.close(fd)
            require(stamp(os.stat(leaf,dir_fd=directory,follow_symlinks=False))==stamp(info),
                    'scheduled policy name changed')
            return b''.join(chunks), info
        finally: os.close(pin)
    def read(self,path):
        directory, leaf=self.parent(path)
        try: return self.read_at(directory,leaf)[0]
        finally: os.close(directory)
    def publish(self,path,raw,mode):
        directory,leaf=self.parent(path,True); temp=None; fd=None
        try:
            try:
                before,info=self.read_at(directory,leaf)
                require(before==raw and stat.S_IMODE(info.st_mode)==mode, 'scheduled policy existing file is foreign')
            except FileNotFoundError: info=None
            # Replacing even identical lower-layer bytes deliberately copies them to the persistent overlay.
            temp='.update-policy-'+os.urandom(16).hex()
            fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=directory)
            view=memoryview(raw)
            while view:
                n=os.write(fd,view); require(n>0,'scheduled policy write was short'); view=view[n:]
            os.fchmod(fd,mode); os.fsync(fd)
            if info is None:
                try: os.stat(leaf,dir_fd=directory,follow_symlinks=False)
                except FileNotFoundError: pass
                else: raise Refused('scheduled policy name appeared')
            else:
                require(stamp(os.stat(leaf,dir_fd=directory,follow_symlinks=False))==stamp(info),
                        'scheduled policy publication changed')
            require(stamp(os.stat(temp,dir_fd=directory,follow_symlinks=False))==stamp(os.fstat(fd)),
                    'scheduled policy temporary name changed')
            os.replace(temp,leaf,src_dir_fd=directory,dst_dir_fd=directory); temp=None
            os.fsync(directory)
            require(self.read_at(directory,leaf)[0]==raw,'scheduled policy readback differs')
        finally:
            if temp is not None and fd is not None:
                try:
                    if stamp(os.stat(temp,dir_fd=directory,follow_symlinks=False))==stamp(os.fstat(fd)):
                        os.unlink(temp,dir_fd=directory)
                except FileNotFoundError: pass
            if fd is not None: os.close(fd)
            os.close(directory)


def command_for(raw):
    try: tree=ast.parse(raw)
    except (ValueError,SyntaxError): raise Refused('scheduled updater source is invalid') from None
    values=[]
    for node in tree.body:
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name)and t.id=='SCHEDULE_POLICY' for t in node.targets):
            try: values.append(ast.literal_eval(node.value))
            except (ValueError,TypeError): raise Refused('scheduled updater capability is invalid') from None
    require(not values or values==[CAPABILITY], 'scheduled updater capability is unsupported')
    return 'scheduled' if values else 'check'


def install(files, verify_only=False):
    raw=files.read(TEMPLATE)
    # Independent migration lock: updater callers take their mutation lock afterwards.
    directory,leaf=files.parent('/run/lumenos-update/policy-migration.lock',True)
    fd=None
    try:
        fd=os.open(leaf,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=directory)
        st=os.fstat(fd)
        require(stat.S_ISREG(st.st_mode)and st.st_uid==files.owner and st.st_nlink==1
                and stat.S_IMODE(st.st_mode)==0o600,'scheduled policy lock is unsafe')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def publish(path, body, mode):
            if not verify_only: files.publish(path,body,mode); return
            parent,leaf=files.parent(path)
            try:
                actual,info=files.read_at(parent,leaf)
                require(actual==body and stat.S_IMODE(info.st_mode)==mode,'scheduled policy is not installed')
            finally: os.close(parent)
        publish(TARGET,raw,0o755)
        for component,unit in (('ui','lumenos-update'),('os','lumenos-os-update')):
            body=('[Service]\nExecStart=\nExecStart='+TARGET+' '+component+'\n').encode()
            publish('/etc/systemd/system/'+unit+'.service.d/50-owner-automatic-policy.conf',body,0o644)
    finally:
        if fd is not None: os.close(fd)
        os.close(directory)


def dispatch(files,component,run=subprocess.run):
    require(component in UPDATERS,'scheduled component is invalid')
    raw=files.read(UPDATERS[component]); command=command_for(raw)
    fd=os.memfd_create('scheduled-updater',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
    try:
        view=memoryview(raw)
        while view:
            n=os.write(fd,view); require(n>0,'scheduled source write was short'); view=view[n:]
        os.fchmod(fd,0o444)
        fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
        os.lseek(fd,0,os.SEEK_SET)
        argv=['/usr/bin/python3','-I','-B','-X','pycache_prefix=/dev/null','/proc/self/fd/'+str(fd),command]
        if component=='ui': argv+=['--component','ui']
        return run(argv,stdin=subprocess.DEVNULL,env={'PATH':'/usr/bin:/usr/local/sbin','LC_ALL':'C'},
                   pass_fds=(fd,),close_fds=True,timeout=7200 if component=='os' else 900).returncode
    finally: os.close(fd)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('component',nargs='?',choices=tuple(UPDATERS))
    parser.add_argument('--install',action='store_true'); parser.add_argument('--verify',action='store_true')
    args=parser.parse_args(argv)
    if int(args.install)+int(args.verify)+int(bool(args.component))!=1:
        parser.error('choose --install, --verify or one component')
    require(os.geteuid()==0,'scheduled policy requires root')
    files=Files()
    try:
        if args.install or args.verify: install(files,verify_only=args.verify); return 0
        return dispatch(files,args.component)
    finally: files.close()


if __name__=='__main__':
    try: sys.exit(main())
    except Refused as exc: sys.exit(str(exc))
    except PermissionError: sys.exit('scheduled policy permission refused')
    except OSError: sys.exit('scheduled policy I/O refused')
    except subprocess.SubprocessError: sys.exit('scheduled updater execution failed')
