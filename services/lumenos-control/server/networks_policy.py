"""Shared validation for a single owner change to the control network list."""
import importlib.util
import ipaddress
from pathlib import Path

spec = importlib.util.spec_from_file_location('network_config', Path(__file__).with_name('config_policy.py'))
CONFIG = importlib.util.module_from_spec(spec)
spec.loader.exec_module(CONFIG)


def plan(networks, op, network, peer, bind=None):
    """Keep the peer admitted and prohibit removal of even an overlapping current range."""
    if type(networks) is not list or op not in ('add', 'remove'):
        raise ValueError('networks_invalid')
    if not all(type(s) is str and 0 < len(s) <= 64 and '%' not in s for s in [*networks, network, peer]):
        raise ValueError('networks_invalid')
    _, slash, prefix = network.partition('/')
    if slash and not (prefix.isascii() and prefix.isdigit()):
        raise ValueError('networks_invalid')
    try:
        address = ipaddress.ip_address(peer)
        entries = CONFIG.networks(networks)
        target, = CONFIG.networks([network])
    except ValueError:
        raise ValueError('networks_invalid') from None
    if not any(address in net for net in entries):
        raise ValueError('networks_current')
    if op == 'add':
        if target in entries:
            raise ValueError('networks_duplicate')
        if len(entries) >= 16:
            raise ValueError('networks_limit')
        entries.append(target)
    else:
        if target not in entries:
            raise ValueError('networks_missing')
        if address in target:
            raise ValueError('networks_current')
        if bind is not None and ipaddress.ip_address(bind) in target:
            raise ValueError('networks_home')
        entries.remove(target)
    return [str(net) for net in entries]
