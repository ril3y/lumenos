#!/usr/bin/python3
"""Create a NEW offline image overlay + receipt; never installs or enables a host.
The ARM64 PAM helper must be built separately from pam-helper.c against the image SDK.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil

BASE=Path(__file__).resolve().parent
REGISTRY=['services/'+name+'.json'for name in ('dim','lightsensor','presence-cam','wakeword')]
# lumenos-motion.service is retired (not registered) but stays here so camera Block still stops it on upgraded Mirrors.
# lumenos-control-camera@.service is the owner's live view helper: the drop-in keeps systemd from starting an instance while the camera is blocked (the helper also reads the gate itself).
PRIVACY_UNITS={'camera':('camhub.service','camhttp@.service','lumenos-control-camera@.service','lumenos-motion.service','lumenos-presence-cam.service','lumenos-lightsensor.service'),'microphone':('lumenos-wakeword.service',)}
PRIVACY_DROPINS={'etc/systemd/system/'+unit+'.d/50-lumenos-privacy.conf':sensor for sensor,units in PRIVACY_UNITS.items()for unit in units}
FILES=['motion_status.py','face_sleep.py','setup_card.py','bootstrap.py','provision-tls.py','privacy_policy.py','privacy_routes.py','privacy-helper.py','camera-view-helper.py','networks_policy.py','networks_routes.py','networks-helper.py','ssh_policy.py','ssh_routes.py','ssh-helper.py','updates_policy.py','updates_routes.py','update-helper.py','update-worker.py','updates-backend.json','service_policy.py','service-helper.py','service_routes.py','indicator.py','native_ownership.py','voice_policy.py','voice_routes.py','voice-helper.py','apps_media.py','apps_admission.py','apps_package.py','apps_store.py','apps_routes.py','apps_stage.py','camera_view.py','apps-helper.py','contract.py','entry.py','runtime.py','schema.py','face.py','openapi_spec.py','config_policy.py','preinstall-check.py','display-v1.json','site/index.html','site/app.js','site/app.css','site/owner.css','site/manrope.woff2','site/manrope-OFL.txt','site/outfit.woff2','site/outfit-OFL.txt','site/face-model.js','site/icon.svg','site/icon-32.png','site/icon-180.png','site/agent.html','site/skill.md','site/openapi.json']
UNITS=['lumenos-control-bootstrap.timer','lumenos-control-bootstrap.service','lumenos-control.timer','lumenos-control.service','lumenos-control-auth.socket','lumenos-control-auth@.service','lumenos-service-control.socket','lumenos-service-control@.service','lumenos-control-updates.socket','lumenos-control-updates@.service','lumenos-control-ui-check.service','lumenos-control-ui-install.service','lumenos-control-os-check.service','lumenos-control-os-install.service','lumenos-control-privacy.socket','lumenos-control-privacy@.service','lumenos-control-camera.socket','lumenos-control-camera@.service','lumenos-control-networks.socket','lumenos-control-networks@.service','lumenos-control-ssh.socket','lumenos-control-ssh@.service','lumenos-control-voice.socket','lumenos-control-voice@.service','lumenos-control-apps.socket','lumenos-control-apps@.service','lumenos-apps-admission.socket','lumenos-apps-admission@.service']
def pin(path):
    data=path.read_bytes();return {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
def backend_pins():
    # The UI updater at the top level (older receipts read only that); the A/B updater and control
    # block tool under os. Single-root images do not ship the os files, so root reports them missing.
    return {'schema':1,**pin(BASE.parents[1]/'lumenos-update/lumenos-update'),'os':{'updater':pin(BASE.parents[1]/'lumenos-ab/lumenos-os-update'),'abctl':pin(BASE.parents[1]/'lumenos-ab/lumenos-abctl'),'delta':pin(BASE.parents[1]/'lumenos-update/os_delta.py')}}
def stage(output,helper):
    output=Path(output);helper=Path(helper);data=helper.read_bytes()
    if not(data[:6]==b'\x7fELF\x02\x01'and int.from_bytes(data[18:20],'little')==183):raise ValueError('ARM64 ELF helper required')
    output.mkdir(mode=0o700)
    try:
        def write(name,data,mode=0o644):
            path=output/name;path.parent.mkdir(parents=True,exist_ok=True)
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
            try:
                view=memoryview(data)
                while view:
                    n=os.write(fd,view)
                    if n<=0:raise OSError('short output write')
                    view=view[n:]
                os.fchmod(fd,mode);os.fsync(fd)
            finally:os.close(fd)
        spec=importlib.util.spec_from_file_location('stage_openapi',BASE/'openapi_spec.py');api=importlib.util.module_from_spec(spec);spec.loader.exec_module(api)
        for f in FILES:
            if f=='updates-backend.json':
                write('usr/local/lib/lumenos-control/'+f,(json.dumps(backend_pins(),sort_keys=True)+'\n').encode());continue
            if f=='site/openapi.json':
                write('usr/local/lib/lumenos-control/'+f,(json.dumps(api.build(BASE/'display-v1.json'),sort_keys=True,indent=2)+'\n').encode());continue
            source=BASE.parent/f if f=='contract.py'else BASE.parents[2]/'agents/skills/lumenos-mirror/SKILL.md'if f=='site/skill.md'else BASE/f
            write('usr/local/lib/lumenos-control/'+f,source.read_bytes())
        for name,sensor in PRIVACY_DROPINS.items():
            condition='[Unit]\nConditionPathExists=/etc/lumenos/privacy/'+sensor+'-allowed\n'
            if '/camhttp@.service.d/'in name:
                # This build has no owner-approved camera preview. Merely allowing
                # a motion sensor must never enable legacy unauthenticated MJPEG.
                condition+='ConditionPathExists=!/\n' # / always exists: legacy unauthenticated preview is unsupported
            write(name,condition.encode())
        # The app store's signing key (namespace lumenos-store only); never the OS release key.
        write('usr/share/lumenos/apps/allowed_signers',(BASE.parents[1]/'lumenos-apps/allowed_signers').read_bytes())
        for f in REGISTRY:write('usr/share/lumenos/services/'+Path(f).name,(BASE/f).read_bytes())
        for f in UNITS:write('etc/systemd/system/'+f,((BASE.parent/f)if f=='contract.py'else (BASE/f)).read_bytes())
        write('usr/local/libexec/lumenos-control-pam',data,0o755)
        write('etc/pam.d/lumenos-control',(BASE/'lumenos-control.pam').read_bytes())
        # The wake-word indicator adapter directory: setgid lumenos-wakeword so the socket control
        # binds there is 0660 lumenos-control:lumenos-wakeword without group membership. credstore
        # holds the Voice bridge token credential (root 0600, written by the voice helper).
        write('usr/lib/tmpfiles.d/lumenos-indicator.conf',b'd /run/lumenos-indicator 2750 lumenos-control lumenos-wakeword -\nd /etc/credstore 0700 root root -\n')
        write('usr/lib/sysusers.d/lumenos-control.conf',b'u lumenos-control - "LumenOS control" /var/lib/lumenos-control /usr/sbin/nologin\nm mirror lumenos-control\n')
        records={str(p.relative_to(output)):{'bytes':p.stat().st_size,'mode':oct(p.stat().st_mode&0o777),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}for p in output.rglob('*')if p.is_file()}
        write('control-component.json',(json.dumps({'schema':1,'state':'staged-not-enabled','files':records,'dependencies':['python3-aiohttp','libpam0g','iproute2','openssl'],'pam_source_sha256':hashlib.sha256((BASE/'pam-helper.c').read_bytes()).hexdigest(),'hardware_qualified':False},sort_keys=True,indent=2)+'\n').encode())
        return records
    except BaseException:shutil.rmtree(output);raise
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--pam-helper',required=True);a=p.parse_args();print(json.dumps(stage(a.output,a.pam_helper),sort_keys=True))
