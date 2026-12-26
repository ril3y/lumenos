"""Read-only owner evidence, never a service command, camera open or UI-state claim."""
import importlib.util
import math
from pathlib import Path
import re
spec=importlib.util.spec_from_file_location('motion_status_trust',Path(__file__).with_name('face_sleep.py'))
P=importlib.util.module_from_spec(spec);spec.loader.exec_module(P)

class Source:
    def __init__(self,presence=Path('/run/lumenos/presence'),health=Path('/run/lumenos/presence-health'),*,trust_root=Path('/'),owner=0):
        self.health=Path(health);self.trust_root=trust_root;self.owner=owner
        self.reader=P.Presence(presence,health,trust_root=trust_root,owner=owner,generation='owner-motion')
    def sample(self,wall,mono):
        missing={'status':'unavailable','reading_age_s':None,'motion_age_s':None}
        try:
            raw=P.trusted_read(self.health,trust_root=self.trust_root,owners={self.owner},limit=128)
            if re.fullmatch(rb'[0-9]+(?:\.[0-9]+)?\n?',raw)is None:return missing
            stamp=float(raw);age=mono-stamp
            if not math.isfinite(age)or age<0:return missing
            if age>5:return {'status':'stale','reading_age_s':round(age,3),'motion_age_s':None}
            value=self.reader.read(wall,mono)
            if value['state']=='unknown':return missing
            return {'status':'fresh','reading_age_s':round(age,3),'motion_age_s':round(max(0.,mono-value['eventMonoS']),3)}
        except (OSError,ValueError,OverflowError):return missing
