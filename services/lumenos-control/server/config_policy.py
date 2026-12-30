"""Dependency-free config admission, shared by runtime and pre-install check."""
import ipaddress
from pathlib import Path
from urllib.parse import urlsplit
LAN_NETWORKS=tuple(ipaddress.ip_network(n)for n in ('127.0.0.0/8','::1/128','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','169.254.0.0/16','fc00::/7','fe80::/10'))
def require(ok,code):
    if not ok:raise ValueError(code)
def networks(values):
    require(isinstance(values,list)and 1<=len(values)<=16,'port_or_networks_invalid')
    try:nets=[ipaddress.ip_network(n)for n in values]
    except (ValueError,TypeError):raise ValueError('unsupported_network_range')from None
    require(all(any(n.version==a.version and n.subnet_of(a)for a in LAN_NETWORKS)for n in nets),'unsupported_network_range')
    return nets
def validate(value):
    require(isinstance(value,dict)and set(value)=={'bind','port','origin','networks','state','cert','key','auth_socket','kiosk_socket'},'config_fields')
    require(type(value['port'])is int and 1024<=value['port']<=65535,'port_or_networks_invalid')
    nets=networks(value['networks'])
    try:addr=ipaddress.ip_address(value['bind'])
    except (ValueError,TypeError):raise ValueError('explicit_lan_bind_required')from None
    require(not addr.is_unspecified and not addr.is_multicast and any(addr.version==n.version and addr in n for n in LAN_NETWORKS),'explicit_lan_bind_required')
    try:origin=urlsplit(value['origin']);port=origin.port or 443
    except (ValueError,TypeError,AttributeError):raise ValueError('https_origin_required')from None
    require(origin.scheme=='https'and origin.hostname and origin.username is None and origin.password is None and not origin.path and not origin.query and not origin.fragment and port==value['port'],'https_origin_required')
    for key in ('state','cert','key','auth_socket','kiosk_socket'):
        v=value[key];require(isinstance(v,str)and Path(v).is_absolute()and '..'not in Path(v).parts,'absolute_file_required')
    kiosk_socket(value['kiosk_socket'])
    return addr,nets

# Only this historical default is projected, read-only, for persisted /etc configs.
LEGACY_KIOSK_SOCKET='/run/lumenos-control/kiosk.sock'
KIOSK_SOCKET='/run/lumenos-kiosk-proxy/kiosk.sock'
def kiosk_socket(value):
    require(value in (LEGACY_KIOSK_SOCKET,KIOSK_SOCKET),'kiosk_socket_invalid')
    return KIOSK_SOCKET
