"""Display-v1 schema interpreter. No URLs are fetched. Same artifact as signed UI."""
import copy
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

SCHEMA=json.loads(Path(__file__).with_name('display-v1.json').read_text())
class Refused(Exception):
    def __init__(self,status,code):super().__init__(code);self.status=status;self.code=code

def need(ok,status,code):
    if not ok:raise Refused(status,code)
def identifier(v):return isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',v) is not None
def canonical(v):return json.dumps(v,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)
def parse(raw):
    need(0<len(raw)<=65536,400,'body_size')
    def pairs(rows):
        out={}
        for k,v in rows:need(k not in out,400,'duplicate_field');out[k]=v
        return out
    def constant(_):raise Refused(400,'nonfinite_json')
    try:result=json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=constant)
    except (ValueError,UnicodeError,RecursionError):raise Refused(400,'invalid_json') from None
    def depth(v,n=0):
        need(n<=12,400,'json_depth')
        if isinstance(v,dict):
            for x in v.values():depth(x,n+1)
        elif isinstance(v,list):
            for x in v:depth(x,n+1)
    depth(result);need(isinstance(result,dict),400,'object_required');return result

def validate(rule,v):
    if 'oneOf' in rule:
        out=[]
        for branch in rule['oneOf']:
            try:out.append(validate(branch,v))
            except Refused:pass
        need(len(out)==1,400,'content_shape');return out[0]
    if 'const' in rule:need(type(v) is type(rule['const']) and v==rule['const'],400,'constant')
    if 'enum' in rule:need(v in rule['enum'],400,'enum')
    typ=rule.get('type')
    if typ=='object':
        need(isinstance(v,dict) and set(v)<=set(rule['properties']) and set(rule.get('required',[]))<=set(v),400,'fields')
        return {k:validate(r,v[k]) if k in v else copy.deepcopy(r['default']) for k,r in rule['properties'].items() if k in v or 'default'in r}
    if typ=='array':
        need(isinstance(v,list) and rule.get('minItems',0)<=len(v)<=rule['maxItems'],400,'array_bound')
        return [validate(rule['items'],x) for x in v]
    if typ=='string':
        need(isinstance(v,str),400,'string')
        try:raw=v.encode('utf-8')
        except UnicodeError:raise Refused(400,'unicode') from None
        need(len(raw)<=rule.get('x-utf8-bytes',rule['maxLength']) and len(v)>=rule.get('minLength',0),400,'text_size')
        need(not any((ord(c)<32 and not(rule.get('x-multiline') and c in '\n\r\t')) or 127<=ord(c)<160 for c in v),400,'control_text')
        if 'pattern'in rule:need(re.search(rule['pattern'],v) is not None,400,'text_format')
        if rule.get('x-qr-https'):
            try:u=urlsplit(v);port=u.port
            except ValueError:raise Refused(400,'link_invalid') from None
            need(u.scheme=='https' and bool(u.hostname) and not u.username and not u.password and len(v)<=1024 and not any(c.isspace()for c in v),400,'link_invalid')
    if typ=='integer':need(type(v)is int and rule['minimum']<=v<=rule['maximum'],400,'integer_bound')
    if typ=='boolean':need(type(v)is bool,400,'boolean')
    return v

def display(raw):
    # Top-level oneOf branches constrain content; COMMON supplies defaults.
    common={k:r for k,r in SCHEMA.items() if k!='oneOf'}
    v=validate(common,raw)
    branch=next(b for b in SCHEMA['oneOf'] if b['properties']['type']['const']==v['type'])
    v['content']=validate(branch['properties']['content'],raw['content'])
    if 'placement'not in v:v['placement']='toast'if v['type']=='notify'else 'stage'if v['type']=='media'else 'card'
    if v['placement']=='half':v['placement']='card'
    if 'size'not in v:v['size']='read'if v['type']=='notify'else 'read'if (v['type']=='text'and len(v['content']['body'])>600 or v['type']=='list'and len(v['content']['items'])>5)else 'glance'
    if v['type']=='table':v['content']['columns']=[{'label':c,'priority':2}if isinstance(c,str)else c for c in v['content']['columns']]
    if v['type']=='table':need(all(len(row)==len(v['content']['columns'])for row in v['content']['rows']),400,'row_width')
    if v['type']=='text':need(len(v['content']['body'].split('\n'))<=128,400,'line_count')
    need(len(canonical(v).encode())<=32768,400,'message_size');return v
