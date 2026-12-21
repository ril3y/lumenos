#!/usr/bin/env python3
"""Host-side stdio MCP entry point. No Hermes configuration is edited here."""
import argparse
import importlib.metadata
import importlib.util
from pathlib import Path
import sys


def local(name):
    spec=importlib.util.spec_from_file_location('lumenos_'+name,Path(__file__).resolve().with_name(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--requests',action='store_true',help='enable the optional transcript-queue tools')
    args=parser.parse_args()
    https=local('https_client')
    try:client=https.Client.from_config(args.config)
    except https.Refused as e:
        print('mirror-mcp: '+str(e),file=sys.stderr);return 78
    try:
        if importlib.metadata.version('mcp')!='2.3.0':
            print('mirror-mcp: requires the reviewed mcp==2.3.0 environment',file=sys.stderr);return 78
        from mcp.server import MCPServer
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        print('mirror-mcp: install the reviewed standalone MCP dependencies',file=sys.stderr);return 78
    server=MCPServer('LumenOS Mirror',version='0.1.0',log_level='ERROR',debug=False)
    class API:
        def request(self,*args,**kwargs):
            try:return client.request(*args,**kwargs)
            except https.Refused as e:raise ToolError(str(e)) from None
    if args.requests:
        local('mcp_tools').register(server,API(),include_requests=True) # Legacy transcript prototype only.
    else:
        local('display_tools').register(server,API())
    server.run(transport='stdio')
    return 0


if __name__=='__main__':raise SystemExit(main())
