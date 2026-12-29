#!/usr/bin/env python3
"""Metadata-only control of an existing Hermes voice owner. Never starts a gateway or model."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import uuid


class NotOwned(RuntimeError):
    """The named session exists but is not the one this bridge created and recorded."""


async def control(client, action, title, cwd, error_type=RuntimeError, owned=None, generation=None):
    """ensure: create the bounded voice session if missing, else require it to be the recorded
    bridge-created session (an existing session's frozen policy is not readable here, so only
    the bridge's own creation is trusted), and report its execution generation and state.
    interrupt: stop exactly the given execution generation of the recorded session; the gateway
    refuses any other generation (stale_generation), so a newer or foreign turn is never stopped."""
    created = False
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
        created = True
    sid = snapshot['stored_session_id']
    if not created and (owned is None or sid != owned):
        raise NotOwned('session_not_owned')
    if action == 'interrupt':
        if type(generation) is not int or generation < 0:
            raise RuntimeError('an exact execution generation is required')
        try:
            reply = await client.rpc('session.interrupt', session_id=sid, execution_generation=generation,
                                     _timeout=1)
        except error_type as error:
            if str(error) == 'stale_generation':
                return {'status': 'not_running', 'session_id': sid}
            raise
        return {'status': reply.get('status', 'interrupted'), 'session_id': sid}
    return {'status': 'ready', 'session_id': sid, 'created': created,
            'generation': snapshot.get('execution_generation', 0),
            'state': snapshot.get('execution_state', 'idle')}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['ensure', 'interrupt'])
    parser.add_argument('--owned', help='stored session id this bridge created and recorded')
    parser.add_argument('--generation', type=int, help='interrupt: the exact execution generation')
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
            return await control(client, args.action, args.session, args.cwd, GatewayClientError,
                                 owned=args.owned, generation=args.generation)
    try:
        result = asyncio.run(run())
    except NotOwned:
        print(json.dumps({'status': 'session_not_owned'}))
        return 2
    except Exception as error:
        # No endpoint, transcript or credential data enters the bridge log.
        print(json.dumps({'status': 'control_failed', 'error_class': type(error).__name__}))
        return 2
    print(json.dumps(result))
    return 0 if result['status'] in ('ready', 'interrupted', 'not_running') else 2


if __name__ == '__main__':
    raise SystemExit(main())
