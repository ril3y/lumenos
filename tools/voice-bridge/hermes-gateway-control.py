#!/usr/bin/env python3
"""Metadata-only control of an existing Hermes voice owner. Never starts a gateway or model."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import uuid


async def control(client, action, title, cwd, error_type=RuntimeError):
    try:
        snapshot = await client.rpc('session.resume', title=title, _timeout=1)
    except error_type as error:
        if action != 'ensure' or str(error) != 'not_found':
            raise
        description = await client.rpc('runtime.describe', _timeout=1)
        contract = description.get('session_create', {})
        policy = {'title': title, 'toolsets': ['mirror'], 'reasoning': 'none', 'max_turns': 4, 'cwd': cwd}
        if not set(policy) <= set(contract.get('parameters', [])):
            raise RuntimeError('gateway cannot freeze the bounded voice session policy')
        source = 'oneshot' if 'oneshot' in contract.get('sources', []) else 'cli'
        snapshot = await client.rpc('session.create', request_id=uuid.uuid4().hex, source=source,
                                    _timeout=1, **policy)
    sid = snapshot['stored_session_id']
    if action == 'interrupt':
        reply = await client.rpc('session.interrupt', session_id=sid,
                                 execution_generation=snapshot.get('execution_generation', 0), _timeout=1)
        return {'status': reply.get('status'), 'session_id': sid}
    return {'status': 'ready', 'session_id': sid}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['ensure', 'interrupt'])
    parser.add_argument('--profile-home', type=Path, required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--cwd', required=True)
    args = parser.parse_args(argv)
    home = args.profile_home.expanduser().resolve()
    if home.parent.name != 'profiles' or not (home / 'config.yaml').is_file():
        parser.error('an explicit existing named profile is required')
    os.environ['HERMES_HOME'] = str(home)
    # Interpreter is resolved through Hermes' published --print-runtime-command boundary.
    sys.path.insert(0, str(home.parent.parent / 'hermes-agent'))
    sys._hermes_pin_default_home = True
    import hermes_bootstrap  # noqa: F401 — use this installation's managed dependencies
    from hermes_cli.gateway_client import GatewayClientError, connect_gateway
    from hermes_cli.sessions_owner import live_owner
    endpoint = live_owner()  # Discovery only; passing the explicit endpoint avoids autostart.
    if endpoint is None:
        print(json.dumps({'status': 'owner_not_ready'}))
        return 2

    async def run():
        async with connect_gateway(endpoint) as client:
            return await control(client, args.action, args.session, args.cwd, GatewayClientError)
    try:
        result = asyncio.run(run())
    except Exception as error:
        # No endpoint, transcript or credential data enters the bridge log.
        print(json.dumps({'status': 'control_failed', 'error_class': type(error).__name__}))
        return 2
    print(json.dumps(result))
    return 0 if result['status'] in ('ready', 'interrupted') else 2


if __name__ == '__main__':
    raise SystemExit(main())
