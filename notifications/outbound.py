"""Validate the exact URL read on stdin and pin curl's connection to a vetted IP."""
import ipaddress
import re
import signal
import socket
import sys
from urllib.parse import urlsplit


def destination(url, kind, private=False):
    if not re.fullmatch(r'https://[A-Za-z0-9.:\[\]/_%?=+&@,~-]+', url, re.ASCII):
        raise ValueError()
    parts = urlsplit(url)
    host, port = parts.hostname, parts.port
    if not host or port == 0 or parts.netloc.endswith(':') or parts.username is not None or '%' in host:
        raise ValueError()
    if kind == 'telegram' and not re.fullmatch(r'[/A-Za-z0-9._-]*', parts.path + ('?' if '?' in url else '')):
        raise ValueError()
    if ':' in host:
        if parts.netloc != '[' + host + ']' + (':' + str(port) if port else ''):
            raise ValueError()
        ipaddress.IPv6Address(host)
    elif not all(re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', s) for s in host.split('.')):
        raise ValueError()
    answers = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    for answer in answers:
        addr = ipaddress.ip_address(answer[4][0])
        addr = getattr(addr, 'ipv4_mapped', None) or addr
        if addr.is_link_local or addr.is_multicast or addr.is_unspecified or (
                not private and (not addr.is_global or addr.is_reserved or addr.is_loopback)):
            raise ValueError()
    ip = answers[0][4][0]
    return '::' + ('[' + ip + ']' if ':' in ip else ip) + ':' + str(port or 443)


if __name__ == '__main__':
    signal.alarm(6)
    try:
        print(destination(sys.stdin.read(8194).removesuffix('\n'), sys.argv[1],
                          sys.argv[2:] == ['--allow-private-proxy']))
    except (OSError, ValueError, IndexError):
        sys.exit(1)
