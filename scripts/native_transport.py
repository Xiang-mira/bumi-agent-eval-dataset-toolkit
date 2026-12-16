"""Mirror an existing static Windows loopback proxy into isolated Codex children only."""
from fnmatch import fnmatchcase
import ipaddress
import os
import re
import sys


def _windows_settings():
    # Read the active connection. Never resolve a PAC URL or perform proxy discovery here.
    import ctypes as ct

    class ProxyConfig(ct.Structure):
        _fields_ = [('detect', ct.c_int), ('pac', ct.c_void_p),
                    ('server', ct.c_void_p), ('bypass', ct.c_void_p)]

    read = ct.WinDLL('winhttp').WinHttpGetIEProxyConfigForCurrentUser
    read.argtypes, read.restype = [ct.POINTER(ProxyConfig)], ct.c_int
    free = ct.WinDLL('kernel32').GlobalFree
    free.argtypes, free.restype = [ct.c_void_p], ct.c_void_p
    config = ProxyConfig()
    if not read(ct.byref(config)):
        return None
    try:
        if config.detect or config.pac or not config.server:
            return None
        return ct.wstring_at(config.server), ct.wstring_at(config.bypass) if config.bypass else ''
    finally:
        for ptr in (config.server, config.bypass, config.pac):
            if ptr:
                free(ptr)


def _bypassed(value):
    # A Windows bypass list can include wildcards. NO_PROXY also accepts domain suffixes.
    domains = ('chatgpt.com', 'openai.com', 'oaistatic.com', 'oaiusercontent.com')
    for entry in re.split(r'[,;\s]+', value.lower()):
        host = entry.split('://')[-1].split('/')[0].split(':')[0].lstrip('.').rstrip('.')
        if not host or host == '<local>':
            continue
        if any(host.endswith('.'+domain) or domain.endswith('.'+host)
               or fnmatchcase(domain, host) or fnmatchcase('api.'+domain, host)
               for domain in domains):
            return True
    return False


def _proxy(env):
    if (sys.platform != 'win32' or os.environ.get('BUMI_TRANSPORT', 'auto') != 'auto'
            or env.get('BUMI_TRANSPORT', 'auto') != 'auto'):
        return None
    for key in env:
        name = key.upper()
        if name == 'NO_PROXY':
            if _bypassed(env[key]):
                return None
        elif name == 'PROXY' or name.endswith('_PROXY'):
            return None
    try:
        settings = _windows_settings()
    except (OSError, ValueError, AttributeError):
        return None
    if not settings:
        return None
    server, bypass = settings
    # Match the entire endpoint. No credentials, per-scheme lists, paths, or remote hosts.
    match = re.fullmatch(r'(?:http://)?(localhost|\[::1\]|127(?:\.[0-9]{1,3}){3}):([0-9]{1,5})',
                         server, re.IGNORECASE | re.ASCII)
    if not match or not 1 <= int(match[2]) <= 65535 or _bypassed(bypass):
        return None
    if match[1].startswith('127.'):
        try:
            ipaddress.IPv4Address(match[1])
        except ValueError:
            return None
    return server if '://' in server else 'http://' + server


def mode():
    """Freeze only the route type, never the endpoint or the bypass list."""
    return 'windows_loopback' if _proxy(os.environ) else 'inherit'


def apply(env):
    """Modify only the sanitized environment prepared for the child process."""
    url = _proxy(env)
    if not url:
        return 'inherit'
    for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
        env[key] = url
    for key in [k for k in env if k.upper() == 'NO_PROXY'] or ['NO_PROXY']:
        previous = env.get(key, '')
        present = {name.strip().lower() for name in previous.split(',')}
        extra = [name for name in ('localhost', '127.0.0.1', '::1') if name not in present]
        env[key] = ','.join(([previous] if previous else []) + extra)
    return 'windows_loopback'
