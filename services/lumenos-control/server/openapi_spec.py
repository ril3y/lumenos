"""Pure offline OpenAPI 3.1 producer. No socket, credentials or per-device values."""
import copy
import importlib.util
import json
from pathlib import Path

def face_module():
    spec=importlib.util.spec_from_file_location('openapi_face',Path(__file__).with_name('face.py'));module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
FACE_ERRORS=['face_fields','face_too_large','face_app_unknown','face_option_invalid','face_id_duplicate','face_limit','face_app_duplicate','face_slot_invalid','face_rect_invalid','containers_overlap','face_too_small','face_timing','face_contrast','face_tint','face_history_unknown','face_revision_changed',
             'face_page_invalid','face_page_duplicate','face_home_required','face_rule_invalid','face_page_slot_missing','face_upgrade_required']

def build(schema_path=None):
    display=json.loads(Path(schema_path or Path(__file__).with_name('display-v1.json')).read_text());face=face_module()
    ref=lambda name:{'$ref':'#/components/schemas/'+name}
    body=lambda schema:{'required':True,'content':{'application/json':{'schema':schema}}}
    response=lambda description,schema=None,mime='application/json':dict(description=description,**({'content':{mime:{'schema':schema}}}if schema else {}))
    error=ref('Error')
    errors={str(n):response(text,error)for n,text in [(400,'Malformed or invalid fields'),(401,'Credentials/session not confirmed'),(403,'Scope, Host, LAN or origin refused'),(404,'Unknown route'),(405,'Method refused'),(408,'Request deadline'),(409,'Conflict, quota or changed retry'),(413,'Body too large'),(415,'Unencoded application/json required'),(422,'Capability unavailable'),(429,'Rate limit/backoff'),(503,'Clock, authentication or service unavailable')]}
    errors['429']['headers']={'Retry-After':{'description':'Wait this many seconds before retrying.','schema':{'type':'string'}}}
    identifier=copy.deepcopy(display['properties']['id'])
    idem={'name':'Idempotency-Key','in':'header','required':True,'description':'Reuse with identical JSON for a retry within the 3600-second in-memory window; restart clears it. Later replays may be new requests. New content needs a new key.','schema':identifier}
    param={'name':'id','in':'path','required':True,'schema':identifier}
    origin={'name':'Origin','in':'header','required':True,'description':'Must exactly match the configured device origin.','schema':{'type':'string','format':'uri'}}
    paths={}
    def add(path,method,summary,*,schema=None,result=None,status='200',security=None,params=None,mime='application/json',description='',scopes=None):
        op={'summary':summary,'description':description,'security':security if security is not None else [],'responses':{status:response('Success',result,mime),**copy.deepcopy(errors)}}
        if schema is not None:op['requestBody']=body(schema)
        if params:op['parameters']=copy.deepcopy(params)
        if scopes:op['x-required-scopes']=scopes
        paths.setdefault(path,{})[method]=op
    bearer=[{'bearerAuth':[]}];owner=[{'ownerSession':[]}];mutation=[{'ownerSession':[],'csrfToken':[]}]
    schemas={
      'Display':display,
      'Notify':{'allOf':[ref('Display'),{'type':'object','properties':{'type':{'const':'notify'}}}]},
      'Empty':{'type':'object','additionalProperties':False},
      'Error':{'type':'object','required':['error'],'additionalProperties':False,'properties':{'error':{'type':'string','minLength':1},'at':{'type':'string','maxLength':128,'pattern':'^[a-zA-Z0-9_.\\[\\]]*$','description':'Field pointer for face_* refusals, e.g. containers[2].visibility.fadeInMs; empty for the document root.'}},'x-face-error-codes':FACE_ERRORS},
      'Accepted':{'type':'object','required':['schema','id','revision','status','ttl_s','placement'],'properties':{'schema':{'const':1},'id':identifier,'revision':{'type':'integer','minimum':1},'status':{'const':'accepted'},'ttl_s':copy.deepcopy(display['properties']['ttl_s']),'placement':{'enum':['toast','card','stage']}}},
      'Cleared':{'type':'object','required':['status'],'properties':{'status':{'const':'cleared'}}},
      'State':{'type':'object','required':['schema','capabilities','status','docs'],'properties':{'schema':{'const':1},'status':{'enum':['connected','kiosk_unavailable']},'capabilities':{'type':'object','description':'Regions-v2: newest foreground retires previous, no resurrection; independent <=3 toast lane. half aliases card. layout:regions-v2 only with fresh matching renderer heartbeat. Assets, media and audio currently false. No camera/audio/presence data.'},'docs':{'type':'object','required':['skill','openapi'],'properties':{'skill':{'type':'string','format':'uri'},'openapi':{'type':'string','format':'uri'}}}}},
      'Password':{'type':'string','minLength':1,'maxLength':256,'x-utf8-bytes':256,'writeOnly':True},
      'Login':{'type':'object','required':['password'],'additionalProperties':False,'properties':{'password':ref('Password')}},
      'Csrf':{'type':'object','required':['csrf'],'properties':{'csrf':{'type':'string','pattern':'^[0-9a-f]{64}$'}}},
      'Settings':{'type':'object','required':['units','idleSleepSec'],'additionalProperties':False,'properties':{'units':{'enum':['F','C']},'idleSleepSec':{'type':'integer','minimum':10,'maximum':3600},'textScale':{'enum':[.85,1,1.25,1.5]}}},
      'SettingsChange':{'type':'object','required':['revision','settings'],'additionalProperties':False,'properties':{'revision':{'type':'integer'},'settings':ref('Settings')}},
      'Face':copy.deepcopy(face.SCHEMA),
      'FacePages':copy.deepcopy(face.PAGES_SCHEMA),
      'FaceChange':{'type':'object','required':['revision','face'],'additionalProperties':False,'properties':{'revision':{'type':'integer'},'face':{'oneOf':[ref('Face'),ref('FacePages')]}},
                    'description':'Schema 1 is accepted and stored as schema 2. A schema-1 save over a face with pages, a renamed Home or rules is refused with 409 face_upgrade_required (nothing is lost); revert is the explicit way back to an older layout.'},
      'FaceWarning':{'type':'object','required':['warning','at'],'additionalProperties':False,'properties':{'warning':{'enum':['keep_clear_crossed','window_overlap']},'at':{'type':'string'}}},
      'FaceRevision':{'type':'object','required':['revision'],'properties':{'revision':{'type':'integer','minimum':1},'warnings':{'type':'array','items':ref('FaceWarning')}}},
      'FaceReset':{'type':'object','required':['revision'],'additionalProperties':False,'properties':{'revision':{'type':'integer'}}},
      'FaceRevert':{'type':'object','required':['revision','to'],'additionalProperties':False,'properties':{'revision':{'type':'integer'},'to':{'type':'integer','description':'A revision from history (newest 10).'}}},
      'FacePreview':{'type':'object','required':['face'],'additionalProperties':False,'properties':{'face':{'oneOf':[ref('Face'),ref('FacePages')]},'page':{'type':'string','description':'The page to preview (default Home); 400 face_page_invalid at page when the face has no such page. The Mirror shows that page alone, rules disabled.'}}},
      'FacePreviewStarted':{'type':'object','required':['expiresInS'],'properties':{'expiresInS':{'const':120},'warnings':{'type':'array','items':ref('FaceWarning')}}},
      'FaceOwner':{'type':'object','required':['revision','isDefault','face','default','catalog','history','preview','warnings','mirrorTime','nowShowing'],'properties':{'revision':{'type':'integer','minimum':0},'isDefault':{'type':'boolean'},'face':ref('FacePages'),'default':ref('FacePages'),
        'mirrorTime':{'type':'object','required':['epochS','tz','clockValid'],'properties':{'epochS':{'type':'integer'},'tz':{'type':'string','description':'The Mirror\u2019s IANA zone; schedules use it, never the browser\u2019s.'},'clockValid':{'type':'boolean'}}},
        'nowShowing':{'type':'object','required':['source','page','asleep','why','nextBoundary','motion'],'description':'A SCHEDULE PREDICTION from the Mirror clock, not evidence of what the renderer shows; motion is not applied (the server has no trusted presence input).','properties':{'source':{'const':'schedule-prediction'},'page':{'type':'string'},'asleep':{'type':'boolean'},'why':{'enum':['sleep','window','home','clock','motion']},'nextBoundary':{'type':['integer','null'],'description':'Wall-clock minutes to the next schedule edge.'},'motion':{'const':'not-applied'}}},'catalog':{'type':'object'},'history':{'type':'array','maxItems':10,'items':{'type':'object','required':['revision','ts'],'properties':{'revision':{'type':'integer'},'ts':{'type':'number'}}}},'preview':{'type':'object','required':['active','expiresInS'],'properties':{'active':{'type':'boolean'},'expiresInS':{'type':'integer','minimum':0}}},'warnings':{'type':'array','items':ref('FaceWarning')}}},
      'KeyCreate':{'type':'object','required':['name','scopes','expires_at','password'],'additionalProperties':False,'properties':{'name':{'type':'string','minLength':1,'maxLength':64,'x-utf8-bytes':64},'scopes':{'type':'array','minItems':1,'items':{'enum':['cards:write','state:read']}},'expires_at':{'type':['number','null'],'description':'UTC epoch seconds, future and within366days; null means no expiry.'},'password':ref('Password')}}
    }
    note='Typed data only. Validated image/gallery/media/audio currently return422; show never starts native playback. Regions-v2 replaces and retires the previous foreground; retries do not reclaim it. Toasts have a separate lane of at most three; half aliases card. Accepted is not proof a person saw the message.'
    add('/v1/show','post','Show typed content',schema=ref('Display'),result=ref('Accepted'),status='201',security=bearer,params=[idem],description=note,scopes=['cards:write'])
    add('/v1/notify','post','Show typed notification',schema=ref('Notify'),result=ref('Accepted'),status='201',security=bearer,params=[idem],description='type must be notify; no wake or playback.',scopes=['cards:write'])
    add('/v1/clear','post','Clear this key’s messages',schema=ref('Empty'),result=ref('Cleared'),security=bearer,params=[idem],scopes=['cards:write'])
    add('/v1/show/{id}','delete','Clear this key’s message ID',result=ref('Cleared'),security=bearer,params=[param],description='Idempotent no-op for an unknown or another publisher’s ID. No Idempotency-Key required.',scopes=['cards:write'])
    add('/v1/state','get','Read capabilities and kiosk heartbeat',result=ref('State'),security=bearer,scopes=['state:read'])
    add('/owner/login','post','Owner password sign-in',schema=ref('Login'),result=ref('Csrf'),params=[origin],description='Creates Secure HttpOnly SameSite=Strict __Host-lumenos cookie. Fixed mirror account; per-peer and root failure backoff.')
    add('/owner/logout','post','End this owner session',result={'type':'object'},security=mutation,params=[origin])
    add('/owner/state','get','Resume owner session and CSRF',result={'type':'object'},security=owner,description='Exact Origin, or absent Origin with Sec-Fetch-Site:same-origin; account check. Includes CSRF, key metadata, settings; no raw keys/root permits. Not an agent-key route.')
    add('/owner/keys','post','Create scoped agent key',schema=ref('KeyCreate'),result={'type':'object'},status='201',security=mutation,params=[origin],description='Password re-entry required. Raw key returned once only.')
    add('/owner/keys/{id}','delete','Revoke agent key',schema=ref('Login'),result={'type':'object'},security=mutation,params=[param,origin],description='Password re-entry required.')
    add('/owner/settings','put','Update allowed display settings',schema=ref('SettingsChange'),result={'type':'object'},security=mutation,params=[origin])
    service_action={'type':'object','additionalProperties':False,'properties':{'action':{'enum':['start','stop','restart']},'mode':{'enum':['automatic','manual','off']},'password':ref('Password')},'oneOf':[{'required':['action'],'not':{'required':['mode']}},{'required':['mode'],'not':{'required':['action']}}]}
    add('/owner/services','get','List registered service status',result={'type':'object','required':['services'],'properties':{'services':{'type':'array','maxItems':32,'items':{'type':'object'}}}},security=owner,description='Same-origin owner only. Reports runtime state, boot enablement and activation gate separately. No journal or sensor data.')
    add('/owner/services/{id}','post','Control a registered background service',schema=service_action,result={'type':'object'},security=mutation,params=[param,origin],description='Root registry resolves the ID to a fixed unit and activation gate. Camera/microphone start, restart, Manual or Automatic require password re-entry. Off and Stop do not. Conflicting feeders must explicitly be stopped and set Off first. Root audit and shared 12 changes/minute limit. No arbitrary unit, command, path, log, or service registration is accepted.')
    facenote='Face refusals reply {error, at}; codes: '+', '.join(FACE_ERRORS)+'. Warnings never refuse. No password re-entry: history and reset make every change reversible.'
    add('/owner/face','get','Read the owner face layout',result=ref('FaceOwner'),security=owner,description='Same-origin rule of /owner/state. Resolved schema-2 face (NULL row = DEFAULT; a stored schema-1 row is normalized in memory, never rewritten by a read), DEFAULT, catalog, newest-10 history, preview slot, warnings, the Mirror clock and a schedule prediction.')
    add('/owner/face','put','Save the face layout',schema=ref('FaceChange'),result=ref('FaceRevision'),security=mutation,params=[origin],description='Revision-bound; 409 face_revision_changed on a stale revision. '+facenote)
    add('/owner/face/reset','post','Reset the face to DEFAULT',schema=ref('FaceReset'),result=ref('FaceRevision'),security=mutation,params=[origin],description=facenote)
    add('/owner/face/revert','post','Revert to a history revision',schema=ref('FaceRevert'),result=ref('FaceRevision'),security=mutation,params=[origin],description='400 face_history_unknown when to is not in the newest 10. '+facenote)
    add('/owner/face/preview','post','Show an unsaved face on the mirror for 120 s',schema=ref('FacePreview'),result=ref('FacePreviewStarted'),security=mutation,params=[origin],description='One volatile slot; the newest replaces it; a successful save, reset or revert or a restart clears it. '+facenote)
    add('/owner/face/preview/clear','post','End the mirror preview',schema=ref('Empty'),result=ref('Empty'),security=mutation,params=[origin])
    for path,mime,summary in [('/','text/html','Owner settings page'),('/owner.js','text/javascript','Owner UI script'),('/owner.css','text/css','Owner UI styles'),('/qrcode.js','text/javascript','Local QR implementation'),('/manrope.woff2','font/woff2','Owner UI font (SIL OFL 1.1)'),('/manrope-OFL.txt','text/plain','Owner UI font copyright and SIL OFL 1.1 notice'),('/face.js','text/javascript','Face editor script'),('/face-model.js','text/javascript','Face editor model and validator'),('/face.css','text/css','Face editor styles'),('/services.js','text/javascript','Owner service controls'),('/services.css','text/css','Owner service control styles'),('/agent/','text/html','Agent guide'),('/agent/skill.md','text/markdown','Canonical public agent skill')]:
        add(path,'get',summary,result={'type':'string'},mime=mime)
    add('/health','get','Read nonsecret clock readiness',result={'type':'object'})
    add('/openapi.json','get','Read this public OpenAPI document',result={'type':'object'})
    for operations in paths.values():
        if 'get'in operations:
            operations['head']=copy.deepcopy(operations['get']);operations['head']['summary']='Headers: '+operations['get']['summary']
            for row in operations['head']['responses'].values():row.pop('content',None)
    local={'/display':{'get':{'description':'Private Unix peer-UID checked feed, not a LAN endpoint. Query: layout=regions-v2 and/or schema=2 (face_tag for the negotiated face schema), each at most once.'},'head':{'description':'Private Unix feed headers.'}},'/dismiss':{'post':{'description':'Private Unix peer-UID checked revision-bound dismissal, not a LAN endpoint.'}},
           '/face':{'get':{'description':'Private Unix peer-UID checked face delivery {tag, face, expires_in_ms}; the /display reply carries face_tag (^[rp][0-9]{1,12}$) and the renderer fetches this only when it changes. No query (API3): a schema-1 projection of the page the server\u2019s schedule resolves now (only the two system slots while asleep; motion not applied), whose r-tag is an opaque sequence that changes whenever the resolved page or asleep state does, without a write, from a per-process random base. ?schema=2 (API4; on /display too): the stored schema-2 document, r-tag = revision, changing only on writes; the renderer runs the rules. Any other query is refused (400 schema_invalid). expires_in_ms is the remaining lifetime (integer 1..120000) of a temporary preview (p-tag): one page, rules disabled, from the monotonic clock the preview uses; null for a stored face (r-tag). p-tags start from a per-process random base, so they do not repeat across daemon restarts.'},'head':{'description':'Private Unix face headers.'}}}
    return {'openapi':'3.1.0','jsonSchemaDialect':'https://json-schema.org/draft/2020-12/schema','info':{'title':'LumenOS control','version':'1.0.0','description':'Device-relative HTTPS API. The owner supplies the verified base_url/certificate. No default credentials. Every endpoint retains exact Host/LAN checks. Agent keys cannot access owner-cookie routes. JSON bodies<=65536bytes, depth<=12; duplicate keys refused. x-utf8-bytes and other x-* schema annotations describe additional runtime validation.'},'servers':[{'url':'/','description':'This device’s current verified origin; no fixed IP.'}],'paths':paths,'components':{'securitySchemes':{'bearerAuth':{'type':'http','scheme':'bearer','bearerFormat':'opaque owner-issued key'},'ownerSession':{'type':'apiKey','in':'cookie','name':'__Host-lumenos'},'csrfToken':{'type':'apiKey','in':'header','name':'X-CSRF-Token'}},'schemas':schemas},'x-local-unix-routes':local}
