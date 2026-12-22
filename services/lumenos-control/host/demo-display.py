#!/usr/bin/env python3
"""Riley-present dev demo: actual pinned-TLS curl + real MCP stdio calls.
Never run automatically. Uses a dedicated owner-created cards:write,state:read key.
No key in argv/environment/temp files; no media/device/LLM/Hermes-config actions.
"""
import argparse
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit
import uuid

BASE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('demo_https',BASE/'https_client.py');H=importlib.util.module_from_spec(spec);spec.loader.exec_module(H)

def curl_request(config,method,path,body=None,key=None):
    # Validate the exact private files and trust configuration with the same adapter.
    if not H.route(method,path):raise ValueError('Demo route refused')
    client=H.Client.from_config(config);cfg=H.strict_json(H.read_file(config,4096,True));base=urlsplit(cfg['base_url'])
    addresses=[r[4][0]for r in socket.getaddrinfo(client.host,client.port,type=socket.SOCK_STREAM)if H.allowed_peer(r[4][0],client.allow_loopback)]
    if not addresses:raise ValueError('No allowed LAN address for the Mirror')
    peer=addresses[0];resolved='['+peer+']'if ':'in peer else peer
    q=lambda value:json.dumps(value,ensure_ascii=False)
    # Curl config is sent on stdin: Authorization never appears in process argv.
    lines=['url = '+q(cfg['base_url'].rstrip('/')+path),'request = '+q(method),
           'cacert = '+q(cfg['ca_file']),'resolve = '+q(f'{"["+client.host+"]"if ":"in client.host else client.host}:{client.port}:{resolved}'),
           'header = '+q('Authorization: Bearer '+client.token),'header = "Accept: application/json"']
    if key:lines.append('header = '+q('Idempotency-Key: '+key))
    if body is not None:lines+=['header = "Content-Type: application/json"','data = '+q(json.dumps(body,ensure_ascii=True,separators=(',',':')))]
    result=subprocess.run(['/usr/bin/curl','--disable','--config','-','--silent','--show-error','--fail-with-body','--proto','=https','--proxy','','--noproxy','*','--connect-timeout','5','--max-time','10','--max-filesize','65536'],input=('\n'.join(lines)+'\n').encode(),capture_output=True,timeout=15,env={'PATH':'/usr/bin:/bin','LANG':'C'})
    if result.returncode:raise RuntimeError('curl request failed (exit '+str(result.returncode)+'); check certificate, LAN, key/scopes and kiosk')
    if len(result.stdout)>65536:raise ValueError('reply too large')
    return H.strict_json(result.stdout)

def sample(id,body,placement=None):
    value={'schema':1,'id':id,'type':'text','title':'API demo','ttl_s':60,'replace':True,'content':{'body':body}}
    if placement:value['placement']=placement
    return value

def sample_news(id):
    return {**sample(id,''),'type':'list','title':'Sample headlines','content':{'items':[{'title':'Example headline','subtitle':'Demo content, not live news','source':'Example source','link':'https://example.org/demo'}]}}

def curl_demo(config,nonce,pause):
    print('curl GET /v1/state');state=curl_request(config,'GET','/v1/state');print(json.dumps(state))
    if state.get('status')!='connected':raise RuntimeError('The kiosk is not connected. Start the dev kiosk before the visible demo.')
    for index,text in enumerate(('Curl card one','Curl card two')):
        print('curl POST /v1/show (default card)');print(json.dumps(curl_request(config,'POST','/v1/show',sample_news('demo-curl-'+str(index))if index else sample('demo-curl-'+str(index),text),nonce+'-curl-'+str(index))));time.sleep(pause)
    notice={'schema':1,'id':'demo-curl-toast','type':'notify','ttl_s':15,'replace':True,'content':{'text':'Hello!'}}
    print('curl POST /v1/notify (default toast)');print(json.dumps(curl_request(config,'POST','/v1/notify',notice,nonce+'-curl-toast')));time.sleep(pause)
    print('curl DELETE /v1/show/demo-curl-1');print(json.dumps(curl_request(config,'DELETE','/v1/show/demo-curl-1')))

async def mcp_demo(config,nonce,pause,stage):
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    params=StdioServerParameters(command=sys.executable,args=['-I',str(BASE/'server.py'),'--config',str(config)],env={'PATH':os.environ.get('PATH','/usr/bin:/bin')})
    async with Client(params,read_timeout_seconds=15)as client:
        tools=await client.list_tools();print('MCP tools: '+', '.join(t.name for t in tools.tools))
        async def call(name,args=None):
            print('MCP '+name);result=await client.call_tool(name,args or {})
            if result.is_error:raise RuntimeError('MCP tool refused; check its credential/certificate configuration')
            value=result.structured_content if result.structured_content is not None else json.loads(''.join(c.text for c in result.content if c.type=='text'));print(json.dumps(value));return value
        state=await call('get_state')
        if state.get('status')!='connected':raise RuntimeError('The kiosk is not connected. Start it before the visible demo.')
        for index,text in enumerate(('MCP card one','MCP card two')):
            await call('show',{'message':sample_news('demo-mcp-'+str(index))if index else sample('demo-mcp-'+str(index),text),'placement':'card','idempotency_key':nonce+'-mcp-'+str(index)});await asyncio.sleep(pause)
        await call('notify',{'message':{'schema':1,'id':'demo-mcp-toast','type':'notify','ttl_s':15,'replace':True,'content':{'text':'Hello!'}},'idempotency_key':nonce+'-mcp-toast'});await asyncio.sleep(pause)
        await call('clear',{'id':'demo-mcp-1'})
        if stage:
            await call('show',{'message':sample('demo-stage','Explicit Stage'),'placement':'stage','idempotency_key':nonce+'-stage'});await asyncio.sleep(pause)
            await call('clear',{'id':'demo-stage'})

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',type=Path,required=True);p.add_argument('--mode',choices=['curl','mcp','both'],default='both');p.add_argument('--pause',type=float,default=2);p.add_argument('--include-stage',action='store_true',help='also request and then clear an explicit Stage takeover')
    a=p.parse_args();nonce='demo-'+uuid.uuid4().hex[:16]
    if not 0<=a.pause<=30:p.error('pause must be 0..30')
    if a.include_stage and a.mode=='curl':p.error('--include-stage requires mcp or both mode')
    H.Client.from_config(a.config)
    if a.mode in ('curl','both'):curl_demo(a.config,nonce,a.pause)
    if a.mode in ('mcp','both'):asyncio.run(mcp_demo(a.config,nonce,a.pause,a.include_stage))
    print('Demo calls accepted. Riley should confirm the visible cards; HTTP/MCP acceptance alone does not prove rendering.')
if __name__=='__main__':
    try:main()
    except (ImportError,H.Refused,ValueError,RuntimeError,OSError,subprocess.SubprocessError)as error:
        print('Display demo: '+str(error),file=sys.stderr);raise SystemExit(1)
