"""Owner face document (schema 1 and schema 2): pure validation, normalization, page selection
and delivery projections. No I/O, no network; the clock is always an argument.

Contract: tests/fixtures/face/ (face-editor spec section 3 as amended by section 15; face-pages
spec section 8 for schema 2: pages, schedules, motion). The editor (site/face-model.js) and the
renderer (UI repo apps/face-layout.js, apps/face-rules.js) implement the same phases and the same
page selection and must agree on every fixture vector.
SCHEMA, CATALOG and DEFAULT_FACE are byte-for-byte the fixture JSON; PAGES_SCHEMA is
face-pages.schema.json and DEFAULT_PAGES is pages/migrated/default.json; tests pin all of them.
"""
import copy
import json
import math
import re

# Face document schemas this server accepts and delivers (1: single face; 2: pages + rules,
# negotiated with ?schema=2). Read by image/prepare-control.py as a literal; keep it literal.
FACE_SCHEMAS = (1, 2)

SCHEMA=json.loads(r'''{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "lumenos:face/1",
  "type": "object",
  "additionalProperties": false,
  "required": ["schema", "canvas", "theme", "containers"],
  "properties": {
    "schema": {"const": 1},
    "canvas": {
      "type": "object", "additionalProperties": false, "required": ["w", "h"],
      "properties": {"w": {"const": 1080}, "h": {"const": 1920}}
    },
    "theme": {"$ref": "#/$defs/theme"},
    "containers": {"type": "array", "minItems": 2, "maxItems": 12, "items": {"$ref": "#/$defs/container"}}
  },
  "$defs": {
    "hex": {"type": "string", "pattern": "^#[0-9a-f]{6}$"},
    "theme": {
      "type": "object", "additionalProperties": false,
      "required": ["preset", "colors", "font", "clockWeight", "tint"],
      "properties": {
        "preset": {"enum": ["scene", "warm", "cool", "amber", "mono", "custom"]},
        "colors": {"oneOf": [
          {"type": "null"},
          {"type": "object", "additionalProperties": false, "required": ["ink", "soft", "accent"],
           "properties": {"ink": {"$ref": "#/$defs/hex"}, "soft": {"$ref": "#/$defs/hex"}, "accent": {"$ref": "#/$defs/hex"}}}
        ]},
        "font": {"enum": ["manrope"]},
        "clockWeight": {"enum": [200, 250, 300, 400, 500, 600]},
        "tint": {"oneOf": [
          {"type": "null"},
          {"type": "object", "additionalProperties": false, "required": ["color", "alphaPct"],
           "properties": {"color": {"$ref": "#/$defs/hex"}, "alphaPct": {"type": "integer", "minimum": 1, "maximum": 8}}}
        ]}
      }
    },
    "container": {
      "type": "object", "additionalProperties": false,
      "required": ["id", "x", "y", "w", "h", "z", "mode", "align", "cycle", "visibility", "apps"],
      "properties": {
        "id": {"type": "string", "pattern": "^[a-z][a-z0-9-]{0,23}$"},
        "x": {"type": "integer", "minimum": 60, "maximum": 900},
        "y": {"type": "integer", "minimum": 60, "maximum": 1804},
        "w": {"type": "integer", "minimum": 120, "maximum": 960},
        "h": {"type": "integer", "minimum": 56, "maximum": 1800},
        "z": {"type": "integer", "minimum": 0, "maximum": 20},
        "mode": {"enum": ["stack", "cycle"]},
        "align": {"enum": ["start", "center", "end"]},
        "cycle": {"oneOf": [
          {"type": "null"},
          {"type": "object", "additionalProperties": false, "required": ["dwellS", "crossfadeMs"],
           "properties": {
             "dwellS": {"type": "integer", "minimum": 3, "maximum": 600},
             "crossfadeMs": {"type": "integer", "minimum": 0, "maximum": 2000, "multipleOf": 100}}}
        ]},
        "visibility": {
          "type": "object", "additionalProperties": false,
          "required": ["when", "holdS", "fadeInMs", "fadeOutMs", "onUnknown"],
          "properties": {
            "when": {"enum": ["always", "presence"]},
            "holdS": {"type": "integer", "minimum": 5, "maximum": 3600},
            "fadeInMs": {"type": "integer", "minimum": 0, "maximum": 10000, "multipleOf": 100},
            "fadeOutMs": {"type": "integer", "minimum": 0, "maximum": 10000, "multipleOf": 100},
            "onUnknown": {"enum": ["show", "hide"]}
          }
        },
        "apps": {"type": "array", "minItems": 1, "maxItems": 6, "items": {"$ref": "#/$defs/app"}}
      }
    },
    "app": {"oneOf": [
      {"$ref": "#/$defs/a-clock"}, {"$ref": "#/$defs/a-greeting"}, {"$ref": "#/$defs/a-date"},
      {"$ref": "#/$defs/a-brief"}, {"$ref": "#/$defs/a-weather-now"}, {"$ref": "#/$defs/a-forecast"},
      {"$ref": "#/$defs/a-tides"}, {"$ref": "#/$defs/a-wordmark"}, {"$ref": "#/$defs/a-agent-main"},
      {"$ref": "#/$defs/a-toasts"}, {"$ref": "#/$defs/a-keep-clear"}
    ]},
    "a-clock": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "clock"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["size", "format"], "properties": {
        "size": {"enum": ["display", "hero", "title"]}, "format": {"enum": ["locale", "12h", "24h"]}}}}},
    "a-greeting": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "greeting"}, "opts": {"type": "object", "additionalProperties": false, "maxProperties": 0}}},
    "a-date": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "date"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["style"], "properties": {
        "style": {"enum": ["long", "short"]}}}}},
    "a-brief": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "brief"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["lines"], "properties": {
        "lines": {"type": "integer", "minimum": 1, "maximum": 3}}}}},
    "a-weather-now": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "weather-now"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["showRange", "showDescription"], "properties": {
        "showRange": {"type": "boolean"}, "showDescription": {"type": "boolean"}}}}},
    "a-forecast": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "forecast"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["days"], "properties": {
        "days": {"type": "integer", "minimum": 3, "maximum": 5}}}}},
    "a-tides": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "tides"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["showCurve"], "properties": {
        "showCurve": {"type": "boolean"}}}}},
    "a-wordmark": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "wordmark"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["show"], "properties": {
        "show": {"enum": ["onwake", "always", "never"]}}}}},
    "a-agent-main": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "agent-main"}, "opts": {"type": "object", "additionalProperties": false, "maxProperties": 0}}},
    "a-toasts": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "toasts"},
      "opts": {"type": "object", "additionalProperties": false, "required": ["max"], "properties": {
        "max": {"type": "integer", "minimum": 1, "maximum": 3}}}}},
    "a-keep-clear": {"type": "object", "additionalProperties": false, "required": ["app", "opts"], "properties": {
      "app": {"const": "keep-clear"}, "opts": {"type": "object", "additionalProperties": false, "maxProperties": 0}}}
  }
}''')

CATALOG=json.loads(r'''{
  "schema": 1,
  "scales": [0.85, 1, 1.25, 1.5],
  "apps": {
    "clock":       {"role": "time", "slot": false, "dropAtScale": null,
                    "minW": {"display": 420, "hero": 300, "title": 180},
                    "minH": {"display": {"0.85":136,"1":136,"1.25":136,"1.5":136},
                             "hero":    {"0.85":112,"1":112,"1.25":112,"1.5":112},
                             "title":   {"0.85":64, "1":64, "1.25":64, "1.5":64}}},
    "greeting":    {"role": null, "slot": false, "dropAtScale": 1.5,  "minW": 240, "minH": {"0.85":69, "1":78, "1.25":91, "1.5":105}},
    "date":        {"role": null, "slot": false, "dropAtScale": null, "minW": 300, "minH": {"0.85":43, "1":50, "1.25":60, "1.5":71}},
    "brief":       {"role": null, "slot": false, "dropAtScale": 1.25, "minW": 240, "minH": {"0.85":49, "1":55, "1.25":64, "1.5":73}},
    "weather-now": {"role": "temp", "slot": false, "dropAtScale": null, "minW": 280, "minH": {"0.85":201,"1":215,"1.25":238,"1.5":260}},
    "forecast":    {"role": null, "slot": false, "dropAtScale": null, "minWPerDay": 120, "minH": {"0.85":180,"1":200,"1.25":232,"1.5":264}},
    "tides":       {"role": null, "slot": false, "dropAtScale": null, "minW": 400, "minH": {"0.85":150,"1":160,"1.25":180,"1.5":200}},
    "wordmark":    {"role": null, "slot": false, "dropAtScale": null, "minW": 240, "minH": {"0.85":56, "1":56, "1.25":56, "1.5":56}},
    "agent-main":  {"role": "main",  "slot": true, "dropAtScale": null, "minW": 600, "minH": {"0.85":480,"1":480,"1.25":480,"1.5":480}},
    "toasts":      {"role": "toast", "slot": true, "dropAtScale": null, "minW": 480, "minH": {"0.85":120,"1":120,"1.25":120,"1.5":120}},
    "keep-clear":  {"role": "guide", "slot": false, "dropAtScale": null, "minW": 120, "minH": {"0.85":56, "1":56, "1.25":56, "1.5":56}}
  },
  "ladder": {
    "apps": ["forecast", "tides"],
    "gap": [40, 24, 24, 24, 24, 24, 24, 24],
    "days": [5, 5, 4, 3, 3, 3, 3, 3],
    "icons": [true, true, true, true, false, false, false, false],
    "lows": [true, true, true, true, true, true, true, false],
    "station": [true, true, true, true, true, false, false, false],
    "oneLine": [false, false, false, false, false, false, true, true],
    "curve": [98, 56, 56, 56, 56, 56, 56, 56],
    "forecast": {
      "0.85": [167.375, 167.375, 167.375, 167.375, 116.46875, 116.46875, 116.46875, 78.828125],
      "1": [195.171875, 195.171875, 195.171875, 195.171875, 135.984375, 135.984375, 135.984375, 92.390625],
      "1.25": [241.5, 241.5, 241.5, 241.5, 168.5, 168.5, 168.5, 115.0],
      "1.5": [287.78125, 287.78125, 287.78125, 287.78125, 200.984375, 200.984375, 200.984375, 137.59375]
    },
    "tideLine": {
      "0.85": 53.03125,
      "1": 62.390625,
      "1.25": 78.0,
      "1.5": 93.59375
    },
    "tideLines": {
      "0.85": {"station": [[400, 2], [497, 1]], "bare": [[400, 2], [419, 1]]},
      "1": {"station": [[400, 2], [581, 1]], "bare": [[400, 2], [488, 1]]},
      "1.25": {"station": [[400, 3], [480, 2], [720, 1]], "bare": [[400, 2], [604, 1]]},
      "1.5": {"station": [[400, 4], [437, 3], [571, 2], [859, 1]], "bare": [[400, 3], [432, 2], [720, 1]]}
    }
  },
  "occludedByForeground": ["wordmark"],
  "presets": {
    "warm":  {"ink": "#f4f2ee", "soft": "#a9a6a0", "accent": "#e8c27a"},
    "cool":  {"ink": "#eef3f7", "soft": "#9fb0bd", "accent": "#8cc8e8"},
    "amber": {"ink": "#ffd9a0", "soft": "#c9a26a", "accent": "#ffb347"},
    "mono":  {"ink": "#ffffff", "soft": "#b0b0b0", "accent": "#ffffff"}
  }
}''')

DEFAULT_FACE=json.loads(r'''{
  "schema": 1,
  "canvas": {"w": 1080, "h": 1920},
  "theme": {"preset": "scene", "colors": null, "font": "manrope", "clockWeight": 250, "tint": null},
  "containers": [
    {"id": "main", "x": 60, "y": 440, "w": 960, "h": 1000, "z": 0, "mode": "stack", "align": "start", "cycle": null,
     "visibility": {"when": "always", "holdS": 30, "fadeInMs": 0, "fadeOutMs": 0, "onUnknown": "show"},
     "apps": [{"app": "agent-main", "opts": {}}]},
    {"id": "wordmark", "x": 260, "y": 875, "w": 560, "h": 131, "z": 1, "mode": "stack", "align": "center", "cycle": null,
     "visibility": {"when": "always", "holdS": 30, "fadeInMs": 0, "fadeOutMs": 0, "onUnknown": "show"},
     "apps": [{"app": "wordmark", "opts": {"show": "onwake"}}]},
    {"id": "now", "x": 60, "y": 60, "w": 470, "h": 380, "z": 2, "mode": "stack", "align": "start", "cycle": null,
     "visibility": {"when": "always", "holdS": 30, "fadeInMs": 0, "fadeOutMs": 0, "onUnknown": "show"},
     "apps": [{"app": "clock", "opts": {"size": "display", "format": "locale"}},
              {"app": "greeting", "opts": {}},
              {"app": "date", "opts": {"style": "long"}},
              {"app": "brief", "opts": {"lines": 2}}]},
    {"id": "weather", "x": 716, "y": 60, "w": 304, "h": 380, "z": 2, "mode": "stack", "align": "end", "cycle": null,
     "visibility": {"when": "always", "holdS": 30, "fadeInMs": 0, "fadeOutMs": 0, "onUnknown": "show"},
     "apps": [{"app": "weather-now", "opts": {"showRange": true, "showDescription": true}}]},
    {"id": "footer", "x": 60, "y": 1440, "w": 960, "h": 420, "z": 2, "mode": "stack", "align": "start", "cycle": null,
     "visibility": {"when": "always", "holdS": 30, "fadeInMs": 0, "fadeOutMs": 0, "onUnknown": "show"},
     "apps": [{"app": "forecast", "opts": {"days": 5}}, {"app": "tides", "opts": {"showCurve": true}}]},
    {"id": "toasts", "x": 470, "y": 460, "w": 550, "h": 240, "z": 3, "mode": "stack", "align": "start", "cycle": null,
     "visibility": {"when": "always", "holdS": 30, "fadeInMs": 0, "fadeOutMs": 0, "onUnknown": "show"},
     "apps": [{"app": "toasts", "opts": {"max": 3}}]},
    {"id": "keep-clear", "x": 470, "y": 60, "w": 222, "h": 380, "z": 0, "mode": "stack", "align": "start", "cycle": null,
     "visibility": {"when": "always", "holdS": 30, "fadeInMs": 0, "fadeOutMs": 0, "onUnknown": "show"},
     "apps": [{"app": "keep-clear", "opts": {}}]}
  ]
}''')

PRESETS=CATALOG['presets']
PRESETS=CATALOG['presets']
MAX_BYTES=16384;MAX_CONTAINERS=12;MAX_PLACEMENTS=24;SLOTS=('agent-main','toasts');FIT_SCALE='1.5'
FIELDS=copy.deepcopy(SCHEMA);del FIELDS['properties']['containers']['maxItems'] # count is phase 6 (face_limit)
APP_SHAPE={'type':'object','additionalProperties':False,'required':['app','opts'],'properties':{'app':{'type':'string'},'opts':{'type':'object'}}}

# Schema 2 (face-pages spec section 8): pages, schedules and motion. PAGES_SCHEMA is tests/fixtures/face/face-pages.schema.json.
PAGE_ID={'type':'string','pattern':'^[a-z][a-z0-9-]{0,23}$'}
PAGES_SCHEMA={'$schema':SCHEMA['$schema'],'$id':'lumenos:face/2','type':'object','additionalProperties':False,
  'required':['schema','canvas','theme','pages','rules'],
  'properties':{'schema':{'const':2},'canvas':copy.deepcopy(SCHEMA['properties']['canvas']),'theme':{'$ref':'#/$defs/theme'},
                'pages':{'type':'array','minItems':1,'maxItems':6,'items':{'$ref':'#/$defs/page'}},'rules':{'$ref':'#/$defs/rules'}},
  '$defs':dict(copy.deepcopy(SCHEMA['$defs']),**{
    'pageId':PAGE_ID,
    'page':{'type':'object','additionalProperties':False,'required':['id','name','containers'],'properties':{
      'id':{'$ref':'#/$defs/pageId'},'name':{'type':'string','minLength':1,'maxLength':24},
      'containers':{'type':'array','minItems':2,'maxItems':12,'items':{'$ref':'#/$defs/container'}}}},
    'time':{'type':'string','pattern':'^([01][0-9]|2[0-3]):[0-5][0-9]$'},
    'days':{'type':'array','minItems':1,'maxItems':7,'uniqueItems':True,'items':{'type':'integer','minimum':0,'maximum':6}},
    'sleep':{'type':'object','additionalProperties':False,'required':['enabled','start','end','days','wakeOnMotion'],'properties':{
      'enabled':{'type':'boolean'},'start':{'$ref':'#/$defs/time'},'end':{'$ref':'#/$defs/time'},'days':{'$ref':'#/$defs/days'},'wakeOnMotion':{'type':'boolean'}}},
    'window':{'type':'object','additionalProperties':False,'required':['page','start','end','days'],'properties':{
      'page':{'$ref':'#/$defs/pageId'},'start':{'$ref':'#/$defs/time'},'end':{'$ref':'#/$defs/time'},'days':{'$ref':'#/$defs/days'}}},
    'motion':{'type':'object','additionalProperties':False,'required':['page','holdS','fadeInMs','fadeOutMs'],'properties':{
      'page':{'oneOf':[{'type':'null'},{'$ref':'#/$defs/pageId'}]},'holdS':{'type':'integer','minimum':5,'maximum':3600},
      'fadeInMs':{'type':'integer','minimum':0,'maximum':5000,'multipleOf':100},'fadeOutMs':{'type':'integer','minimum':0,'maximum':5000,'multipleOf':100}}},
    'rules':{'type':'object','additionalProperties':False,'required':['sleep','windows','motion'],'properties':{
      'sleep':{'$ref':'#/$defs/sleep'},'windows':{'type':'array','maxItems':12,'items':{'$ref':'#/$defs/window'}},'motion':{'$ref':'#/$defs/motion'}}}})}
# Phase 2 of schema 2 checks shape only; counts, ids, names, times and day items belong to later phases.
FIELDS2=copy.deepcopy(PAGES_SCHEMA);_d=FIELDS2['$defs']
FIELDS2['properties']['pages'].pop('minItems');FIELDS2['properties']['pages'].pop('maxItems')
_d['page']['properties']['containers'].pop('maxItems');_d['rules']['properties']['windows'].pop('maxItems')
_d['pageId']={'type':'string'};_d['page']['properties']['name']={'type':'string'};_d['time']={'type':'string'};_d['days']={'type':'array'}
MAX_BYTES2=49152;MAX_PAGES=6;MAX_WINDOWS=12;TOTAL_CONTAINERS=60;TOTAL_PLACEMENTS=90;HOME='home';SAME_EVENT_S=1
DEFAULT_RULES={'sleep':{'enabled':False,'start':'22:30','end':'06:30','days':[0,1,2,3,4,5,6],'wakeOnMotion':False},
               'windows':[],'motion':{'page':None,'holdS':60,'fadeInMs':600,'fadeOutMs':1500}}
TIME=re.compile(r'([01][0-9]|2[0-3]):[0-5][0-9]')

class Refused(Exception):
    def __init__(self,status,code,at=None):super().__init__(code);self.status,self.code,self.at=status,code,at

def need(ok,code,at):
    if not ok:raise Refused(400,code,at)
def canonical(v):return json.dumps(v,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)
def same(a,b):return type(a)is type(b)and a==b # True is never 1, 1.0 is never 1
def child(at,key):return '%s[%d]'%(at,key)if type(key)is int else (at+'.'+key if at else key)
def overlap(a,b):return a['x']<b['x']+b['w']and b['x']<a['x']+a['w']and a['y']<b['y']+b['h']and b['y']<a['y']+a['h'] # shared edges are fine

def check(rule,v,at,code='face_fields',defs=None):
    """Schema subset interpreter. Object keys are walked in input order, then missing required keys."""
    defs=defs or SCHEMA['$defs']
    if rule.get('$ref')=='#/$defs/app':rule=APP_SHAPE # phase 2 checks an app item's shape only
    elif '$ref'in rule:rule=defs[rule['$ref'].rsplit('/',1)[1]]
    if 'oneOf'in rule: # only {null | X} unions remain here
        if v is None:return
        rule=next(r for r in rule['oneOf']if r.get('type')!='null')
        if '$ref'in rule:rule=defs[rule['$ref'].rsplit('/',1)[1]]
    if 'const'in rule:need(same(v,rule['const']),code,at)
    if 'enum'in rule:need(any(same(v,e)for e in rule['enum']),code,at)
    kind=rule.get('type')
    if kind=='boolean':need(type(v)is bool,code,at)
    elif kind=='integer':need(type(v)is int and rule.get('minimum',v)<=v<=rule.get('maximum',v)and v%rule.get('multipleOf',1)==0,code,at)
    elif kind=='string':need(type(v)is str and('pattern'not in rule or re.fullmatch(rule['pattern'][1:-1],v)is not None),code,at)
    elif kind=='object':
        need(type(v)is dict,code,at)
        if 'properties'in rule or rule.get('maxProperties')==0:
            props=rule.get('properties',{})
            for k,x in v.items():need(k in props,code,child(at,k));check(props[k],x,child(at,k),code,defs)
            for k in rule.get('required',()):need(k in v,code,child(at,k))
    elif kind=='array':
        need(type(v)is list and rule.get('minItems',0)<=len(v)<=rule.get('maxItems',len(v)),code,at)
        if 'items'in rule:
            for i,x in enumerate(v):check(rule['items'],x,child(at,i),code,defs)

def luminance(hex):
    """WCAG 2 relative luminance of #rrggbb."""
    def linear(c):c/=255;return c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4
    r,g,b=(linear(int(hex[i:i+2],16))for i in (1,3,5));return .2126*r+.7152*g+.0722*b

def special(c):
    """The slot or guide app a container holds, else None (an ordinary container)."""
    apps=CATALOG['apps'];return next((a['app']for a in c['apps']if apps[a['app']]['slot']or apps[a['app']]['role']=='guide'),None)
def min_w(a):
    row=CATALOG['apps'][a['app']]
    return row['minWPerDay']*a['opts']['days']if 'minWPerDay'in row else row['minW'][a['opts']['size']]if isinstance(row['minW'],dict)else row['minW']
def min_h(a):
    h=CATALOG['apps'][a['app']]['minH'];return (h[a['opts']['size']]if a['app']=='clock'else h)[FIT_SCALE]
def dropped(a):
    s=CATALOG['apps'][a['app']]['dropAtScale'];return s is not None and s<=float(FIT_SCALE)

def containers(cs,prefix='',missing=('face_slot_invalid','containers')):
    """Schema-1 phases 3-14 over one container list; every `at` gets `prefix`."""
    apps=CATALOG['apps']
    places=[(i,j,a)for i,c in enumerate(cs)for j,a in enumerate(c['apps'])]
    at=lambda i,rest='':'%scontainers[%d]%s'%(prefix,i,rest)
    for i,j,a in places:need(a['app']in apps,'face_app_unknown',at(i,'.apps[%d].app'%j))         # 3
    for i,j,a in places:check(SCHEMA['$defs']['a-'+a['app']]['properties']['opts'],a['opts'],at(i,'.apps[%d].opts'%j),'face_option_invalid') # 4
    ids=set()
    for i,c in enumerate(cs):need(c['id']not in ids,'face_id_duplicate',at(i,'.id'));ids.add(c['id']) # 5
    need(len(cs)<=MAX_CONTAINERS and len(places)<=MAX_PLACEMENTS,'face_limit',prefix+'containers') # 6
    seen=set()
    for i,j,a in places:                                                                         # 7
        if apps[a['app']]['role']=='guide':continue
        need(a['app']not in seen,'face_app_duplicate',at(i,'.apps[%d].app'%j));seen.add(a['app'])
    for i,c in enumerate(cs):                                                                    # 8
        if special(c):
            need(len(c['apps'])==1,'face_slot_invalid',at(i,'.apps'));need(c['mode']=='stack','face_slot_invalid',at(i,'.mode'))
            need(c['cycle']is None,'face_slot_invalid',at(i,'.cycle'));need(c['visibility']['when']=='always','face_slot_invalid',at(i,'.visibility.when'))
    for slot in SLOTS:need(slot in seen,missing[0],missing[1])
    for i,c in enumerate(cs):need(c['x']+c['w']<=1020,'face_rect_invalid',at(i,'.w'));need(c['y']+c['h']<=1860,'face_rect_invalid',at(i,'.h')) # 9
    for i,c in enumerate(cs):                                                                    # 10
        kind=special(c)
        if kind=='agent-main':need(c['w']>=600,'face_rect_invalid',at(i,'.w'));need(c['h']>=480,'face_rect_invalid',at(i,'.h'))
        if kind=='toasts':need(480<=c['w']<=960,'face_rect_invalid',at(i,'.w'));need(120<=c['h']<=480,'face_rect_invalid',at(i,'.h'))
    ordinary=[i for i,c in enumerate(cs)if not special(c)]
    for n,j in enumerate(ordinary):need(not any(overlap(cs[i],cs[j])for i in ordinary[:n]),'containers_overlap',at(j)) # 11
    for i,c in enumerate(cs):need(c['w']>=max(min_w(a)for a in c['apps']),'face_too_small',at(i,'.w')) # 12
    for i,c in enumerate(cs):                                                                    # 13
        if c['mode']=='cycle':floor=max(min_h(a)for a in c['apps'])
        else:floor=next((min_h(a)for a in c['apps']if not dropped(a)),0)
        need(c['h']>=floor,'face_too_small',at(i,'.h'))
    for i,c in enumerate(cs):                                                                    # 14
        if c['mode']=='cycle':need(c['cycle']is not None,'face_timing',at(i,'.cycle'));need(len(c['apps'])>=2,'face_timing',at(i,'.apps'))
        else:need(c['cycle']is None,'face_timing',at(i,'.cycle'))
    return len(cs),len(places)

def theme_checks(theme):
    need((theme['preset']=='custom')==(theme['colors']is not None),'face_fields','theme.colors') # 15
    if theme['colors']is not None:                                                               # 16
        for k,floor in (('ink',.30),('soft',.175),('accent',.175)):need(luminance(theme['colors'][k])>=floor,'face_contrast','theme.colors.'+k)
    tint=theme['tint']
    need(tint is None or luminance(tint['color'])*tint['alphaPct']/100<=.004,'face_tint','theme.tint') # 17

def schema1(value):
    """True when the document takes the schema-1 phases: an object whose schema is the integer 1."""
    return type(value)is dict and same(value.get('schema'),1)

def validate(value):
    """Return a copy of a valid schema-1 or schema-2 document or raise Refused(400, code, at). Phases: fixtures README."""
    if not schema1(value):return validate_pages(value)
    try:size=len(canonical(value).encode())
    except (TypeError,ValueError,RecursionError):raise Refused(400,'face_fields','')from None
    need(size<=MAX_BYTES,'face_too_large','')                                                   # 1
    check(FIELDS,value,'')                                                                      # 2
    containers(value['containers'])                                                             # 3-14
    theme_checks(value['theme'])                                                                # 15-17
    return copy.deepcopy(value)

def page_name(v):
    return 0<len(v)<=24 and any(c!=' 'for c in v)and not any(ord(c)<32 or 127<=ord(c)<160 or ord(c)in (0x2028,0x2029)or 0xD800<=ord(c)<=0xDFFF for c in v)
def days_ok(days,at):
    need(len(days)>0,'face_rule_invalid',at);seen=set()
    for k,d in enumerate(days):need(type(d)is int and 0<=d<=6 and d not in seen,'face_rule_invalid','%s[%d]'%(at,k));seen.add(d)
def range_ok(r,at):
    for k in ('start','end'):need(TIME.fullmatch(r[k])is not None,'face_rule_invalid',at+'.'+k)
    need(r['start']!=r['end'],'face_rule_invalid',at+'.end');days_ok(r['days'],at+'.days')

def validate_pages(value):
    try:size=len(canonical(value).encode())
    except (TypeError,ValueError,RecursionError):raise Refused(400,'face_fields','')from None
    need(size<=MAX_BYTES2,'face_too_large','')                                                  # 1
    check(FIELDS2,value,'',defs=FIELDS2['$defs'])                                               # 2
    pages=value['pages']                                                                        # 3
    need(len(pages)>0,'face_home_required','pages');need(len(pages)<=MAX_PAGES,'face_limit','pages')
    need(pages[0]['id']==HOME,'face_home_required','pages[0].id');ids=set()
    for i,p in enumerate(pages):
        need(re.fullmatch(PAGE_ID['pattern'][1:-1],p['id'])is not None,'face_page_invalid','pages[%d].id'%i)
        need(page_name(p['name']),'face_page_invalid','pages[%d].name'%i)
        need(p['id']not in ids,'face_page_duplicate','pages[%d].id'%i);ids.add(p['id'])
    totals=[containers(p['containers'],'pages[%d].'%i,('face_page_slot_missing','pages[%d].containers'%i))for i,p in enumerate(pages)] # 4
    need(sum(n for n,_ in totals)<=TOTAL_CONTAINERS and sum(m for _,m in totals)<=TOTAL_PLACEMENTS,'face_limit','pages') # 5
    theme_checks(value['theme'])                                                                # 6
    rules=value['rules'];targets=ids-{HOME}                                                     # 7
    range_ok(rules['sleep'],'rules.sleep')
    need(len(rules['windows'])<=MAX_WINDOWS,'face_rule_invalid','rules.windows')
    for j,w in enumerate(rules['windows']):
        need(w['page']in targets,'face_rule_invalid','rules.windows[%d].page'%j);range_ok(w,'rules.windows[%d]'%j)
    need(rules['motion']['page']is None or rules['motion']['page']in ids,'face_rule_invalid','rules.motion.page') # Home allowed (spec 8.9)
    return copy.deepcopy(value)

def upgrade(value):
    """The schema-2 form of a (valid) schema-1 document; a schema-2 document is returned as a copy. No validation."""
    if not schema1(value):return copy.deepcopy(value)
    return {'schema':2,'canvas':copy.deepcopy(value['canvas']),'theme':copy.deepcopy(value['theme']),
            'pages':[{'id':HOME,'name':'Home','containers':copy.deepcopy(value['containers'])}],'rules':copy.deepcopy(DEFAULT_RULES)}
def normalize(value):
    """Validate (schema 1 or 2) and return the schema-2 document."""
    return upgrade(validate(value))
DEFAULT_PAGES=upgrade(DEFAULT_FACE)

def minutes(t):return int(t[:2])*60+int(t[3:])
def contains(r,day,minute):
    """[start,end); an overnight range belongs to the day it starts (Sunday's early hours to Saturday)."""
    s,e=minutes(r['start']),minutes(r['end'])
    if s<e:return day in r['days']and s<=minute<e
    return (day in r['days']and minute>=s)or((day+6)%7 in r['days']and minute<e)
def week(r):
    """The minutes of the week (day*1440+minute) a range contains."""
    s,e=minutes(r['start']),minutes(r['end']);out=set()
    for d in r['days']:
        if s<e:out.update(range(d*1440+s,d*1440+e))
        else:out.update(range(d*1440+s,d*1440+1440));out.update(range((d+1)%7*1440,(d+1)%7*1440+e))
    return out
def warnings(value):
    """Editor/owner notes, never refusals: visible containers crossing a keep-clear guide (per page), overlapping windows. [] for an invalid face."""
    try:validate(value)
    except Refused:return []
    def crossing(cs,prefix):
        guide=lambda c:special(c)=='keep-clear';zones=[c for c in cs if guide(c)]
        return [{'warning':'keep_clear_crossed','at':'%scontainers[%d]'%(prefix,i)}for i,c in enumerate(cs)if not guide(c)and any(overlap(c,z)for z in zones)]
    if schema1(value):return crossing(value['containers'],'')
    out=[w for i,p in enumerate(value['pages'])for w in crossing(p['containers'],'pages[%d].'%i)]
    ws=[week(w)for w in value['rules']['windows']]
    return out+[{'warning':'window_overlap','at':'rules.windows[%d]'%j}for j in range(len(ws))if any(ws[k]&ws[j]for k in range(j))]

def resolve(value):
    """The schema-2 document a stored row means: None (the NULL row) is the built-in DEFAULT; schema 1 is upgraded in memory."""
    return copy.deepcopy(DEFAULT_PAGES if value is None else upgrade(value))

# Which page shows (spec section 2 as amended by 8.3). Pure: callers pass local time, presence and the previous latch.
def local_time(epoch,tz):
    """{day: 0=Sunday..6, minute: 0..1439} of UTC epoch seconds in the IANA zone tz (UTC when the zone is unknown)."""
    import datetime,zoneinfo
    try:zone=zoneinfo.ZoneInfo(tz)
    except (ValueError,zoneinfo.ZoneInfoNotFoundError,TypeError):zone=datetime.timezone.utc
    t=datetime.datetime.fromtimestamp(epoch,zone);return {'day':(t.weekday()+1)%7,'minute':t.hour*60+t.minute}
def number(v):return type(v)in (int,float)and math.isfinite(v)
def next_latch(rules,presence,latch):
    mono=presence['monoS'];gen=presence.get('generation')
    keep=latch if latch and latch.get('generation')==gen and latch['deadlineMonoS']>mono else None
    if presence.get('state')not in ('present','absent'):return keep # unknown never creates or refreshes a latch
    if number(presence.get('eventMonoS')):event=presence['eventMonoS']
    elif number(presence.get('lastMotionAgeS')):event=mono-presence['lastMotionAgeS']
    else:return keep
    if event>mono:return keep
    if keep and event<=keep['eventMonoS']+SAME_EVENT_S:return keep # the same event polled again never extends the hold
    deadline=event+rules['motion']['holdS']
    if deadline<=mono:return keep
    return {'generation':gen,'eventMonoS':event,'deadlineMonoS':deadline}
def next_boundary(rules,day,minute):
    """Wall-clock minutes (1..10080) to the next start or end of enabled sleep or any window; None when there is none."""
    ranges=([rules['sleep']]if rules['sleep']['enabled']else [])+list(rules['windows']);best=None
    for r in ranges:
        s,e=minutes(r['start']),minutes(r['end'])
        for d in r['days']:
            for edge_day,edge in ((d,s),((d+(1 if e<s else 0))%7,e)):
                delta=((edge_day-day)%7)*1440+edge-minute
                if delta<=0:delta+=10080
                best=delta if best is None else min(best,delta)
    return best
def active_page(face,local,presence,latch,rules=None):
    """{page, asleep, why, nextLatch, nextBoundary}: see tests/fixtures/face/rules/README.md."""
    rules=rules or face['rules'];home=face['pages'][0]['id'];motion=rules['motion']['page']
    latch=next_latch(rules,presence,latch);moving=latch is not None
    out=lambda page,asleep,why,boundary:{'page':page,'asleep':asleep,'why':why,'nextLatch':latch,'nextBoundary':boundary}
    if not local['clockValid']:return out(motion,False,'motion',None)if motion and moving else out(home,False,'clock',None)
    day,minute=local['day'],local['minute'];boundary=next_boundary(rules,day,minute)
    window=next((w['page']for w in rules['windows']if contains(w,day,minute)),None)
    sleep=rules['sleep']
    if sleep['enabled']and contains(sleep,day,minute)and not(sleep['wakeOnMotion']and moving):return out(window or home,True,'sleep',boundary)
    if motion and moving:return out(motion,False,'motion',boundary)
    return out(window,False,'window',boundary)if window else out(home,False,'home',boundary)

# Delivery projections (spec 8.1, 8.2, 8.6).
def project(face,page,asleep=False):
    """The schema-1 face an API3 renderer is given for one page: its containers, or only its two system slots while asleep."""
    p=next(x for x in face['pages']if x['id']==page)
    cs=[c for c in p['containers']if special(c)in SLOTS]if asleep else p['containers']
    return {'schema':1,'canvas':copy.deepcopy(face['canvas']),'theme':copy.deepcopy(face['theme']),'containers':copy.deepcopy(cs)}
def single_page(face,page):
    """A schema-2 preview of one page with rules disabled (the page becomes Home, keeping its name)."""
    p=next(x for x in face['pages']if x['id']==page)
    return {'schema':2,'canvas':copy.deepcopy(face['canvas']),'theme':copy.deepcopy(face['theme']),
            'pages':[{'id':HOME,'name':p['name'],'containers':copy.deepcopy(p['containers'])}],'rules':copy.deepcopy(DEFAULT_RULES)}
def rich(face):
    """True when a schema-1 save would lose something: more than one page, a renamed Home or any rule."""
    return len(face['pages'])>1 or face['pages'][0]['name']!='Home' or face['rules']!=DEFAULT_RULES
