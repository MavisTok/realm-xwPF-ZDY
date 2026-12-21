"""Data-only xwPF rules and bounded, private configuration-package extraction."""
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile
import tempfile

RULE = """RULE_ID RULE_NAME RULE_ROLE SECURITY_LEVEL LISTEN_PORT LISTEN_IP THROUGH_IP
REMOTE_HOST REMOTE_PORT FORWARD_TARGET TLS_SERVER_NAME TLS_CERT_PATH TLS_KEY_PATH
WS_PATH WS_HOST RULE_NOTE ENABLED CREATED_TIME BALANCE_MODE TARGET_STATES WEIGHTS
FAILOVER_ENABLED HEALTH_CHECK_INTERVAL FAILURE_THRESHOLD SUCCESS_THRESHOLD
CONNECTION_TIMEOUT MPTCP_MODE PROXY_MODE PROTOCOL""".split()
META = "EXPORT_TIME SCRIPT_VERSION EXPORT_HOST RULES_COUNT HAS_MANAGER_CONF HAS_HEALTH_STATUS PACKAGE_VERSION".split()
PATTERN = {
    'RULE_ID': '[1-9][0-9]{0,8}', 'RULE_ROLE': '[12]', 'PROTOCOL': 'both|tcp|udp',
    'SECURITY_LEVEL': 'standard|ws|(?:ws_)?tls_(?:ca|self)',
    'BALANCE_MODE': 'off|roundrobin|iphash', 'MPTCP_MODE': 'off|send|accept|both',
    'PROXY_MODE': 'off|v[12]_(?:send|accept|both)', 'WEIGHTS': r'(?:[0-9]{1,5}(?:,[0-9]{1,5})*)?',
    'WS_PATH': r'(?:/[a-zA-Z0-9._~%/?=&:+-]*)?', 'RULES_COUNT': '[0-9]{1,6}',
    'EXPORT_HOST': '[a-zA-Z0-9._-]+', 'SCRIPT_VERSION': 'v?[0-9.]+', 'PACKAGE_VERSION': '[0-9.]+',
    'EXPORT_TIME': '[0-9-]{10} [0-9:]{8}', 'CREATED_TIME': '[0-9-]{10} [0-9:]{8}',
}
for k in ('ENABLED', 'FAILOVER_ENABLED', 'HAS_MANAGER_CONF', 'HAS_HEALTH_STATUS'):
    PATTERN[k] = 'true|false'
for k in ('HEALTH_CHECK_INTERVAL', 'FAILURE_THRESHOLD', 'SUCCESS_THRESHOLD', 'CONNECTION_TIMEOUT'):
    PATTERN[k] = '[1-9][0-9]{0,3}'


def check(ok):
    if not ok:
        raise ValueError('invalid configuration')


def port(value):
    check(re.fullmatch('[1-9][0-9]{0,4}', value) and int(value) <= 65535)


def host(value, ip_only=False):
    check('%' not in value)
    if value.startswith('[') and value.endswith(']'):
        ipaddress.IPv6Address(value[1:-1])
        return
    try:
        ipaddress.ip_address(value)
    except ValueError:
        check(not ip_only and len(value) <= 253 and not re.fullmatch('[0-9.]+', value)
              and all(re.fullmatch('[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', x)
                      for x in value.split('.')))


def endpoint(value, listen=False):
    name, number = value.rsplit(':', 1)
    host(name, listen)
    port(number)


def safe_text(value):
    check(isinstance(value, str) and len(value) <= 4096 and
          not re.search(r'[\x00-\x1f\x7f-\x9f"\\$' + chr(96) + r'|]', value))


def validate(items, metadata=False):
    for k, v in items.items():
        check(k in (META if metadata else RULE))
        safe_text(v)
        if k in PATTERN:
            check(re.fullmatch(PATTERN[k], v))
        elif k in ('LISTEN_PORT', 'REMOTE_PORT'):
            port(v)
        elif k == 'THROUGH_IP' and re.fullmatch('[a-zA-Z][a-zA-Z0-9_.-]{0,14}', v):
            continue
        elif k in ('LISTEN_IP', 'THROUGH_IP') and v:
            host(v, True)
        elif k in ('WS_HOST', 'TLS_SERVER_NAME') and v:
            host(v)
        elif k == 'REMOTE_HOST':
            for name in v.split(','):
                host(name)
        elif k == 'FORWARD_TARGET':
            endpoint(v)
        elif k == 'TARGET_STATES' and v:
            for target in v.split(','):
                if not re.fullmatch('target_[0-9]+:(true|false)', target):
                    endpoint(target)
        elif k in ('TLS_CERT_PATH', 'TLS_KEY_PATH') and v:
            check(re.fullmatch('/[a-zA-Z0-9_./-]+', v) and '..' not in Path(v).parts)
    if metadata:
        check({'EXPORT_TIME', 'SCRIPT_VERSION', 'RULES_COUNT'} <= items.keys())
    else:
        check({'RULE_ID', 'RULE_ROLE', 'LISTEN_PORT', 'ENABLED'} <= items.keys())
        check({'REMOTE_HOST', 'REMOTE_PORT'} <= items.keys() if items['RULE_ROLE'] == '1'
              else 'FORWARD_TARGET' in items)
    return items


def parse(path, metadata=False):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        check(stat.S_ISREG(os.fstat(stream.fileno()).st_mode))
        raw = stream.read(65537)
    check(len(raw) <= 65536 and b'\0' not in raw)
    fields = {}
    for line in raw.decode().split('\n'):
        if not line.strip() or line.startswith('#'):
            continue
        key, sep, val = line.partition('=')
        check(sep and key not in fields)
        if len(val) >= 2 and val[0] == val[-1] == '"':
            val = val[1:-1]
        elif not (metadata and key == 'EXPORT_TIME'):
            check(re.fullmatch('[a-zA-Z0-9._:/-]+', val))
        fields[key] = val
    return validate(fields, metadata)


def write_rule(path, pairs, edit):
    check(len(pairs) % 2 == 0 and not path.is_symlink())
    changes = dict(zip(pairs[::2], pairs[1::2]))
    check(len(changes) * 2 == len(pairs))
    fields = parse(path) if edit else {}
    fields.update(changes)
    validate(fields)
    data = ''.join(f'{k}="{v}"\n' if k != 'RULE_ID' else f'{k}={v}\n' for k, v in fields.items())
    check(len(data.encode()) <= 65536)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data.encode())
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def validate_ocr(doc):
    check(isinstance(doc['endpoints'], list) and 0 < len(doc['endpoints']) <= 4096)
    for item in doc['endpoints']:
        endpoint(item['listen'], True)
        endpoint(item['remote'])
        check(isinstance(item.get('extra_remotes', []), list))
        for addr in item.get('extra_remotes', []):
            endpoint(addr)
        for key in ('listen_transport', 'remote_transport', 'balance'):
            safe_text(item.get(key, ''))


def safe_extract_tar(archive, dest, kind):
    # One parser, one immutable input. Bound gzip expansion including PAX headers.
    import gzip
    import io
    limit = 32 * 1024 * 1024
    check(dest.is_dir() and not dest.is_symlink() and not any(dest.iterdir()))
    check(archive.is_file() and not archive.is_symlink() and archive.stat().st_size <= limit)
    with gzip.open(archive) as stream:
        data = stream.read(limit + 1)
    check(len(data) <= limit)
    prefix = {'dog': 'port-traffic-dog-config', 'realm': 'xwPF_config'}[kind]
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as tar:
        files = {}
        for m in tar:
            parts = m.name.split('/')
            check(len(files) < 8192 and m.name not in files and len(parts) <= 4 and parts[0] == prefix
                  and all(re.fullmatch('[a-zA-Z0-9_.-]{1,128}', s) and s not in ('.', '..') for s in parts)
                  and (m.isdir() or m.type in (tarfile.REGTYPE, tarfile.AREGTYPE))
                  and not m.sparse and 0 <= m.size <= limit)
            files[m.name] = m
        for name, m in files.items():
            if m.isdir():
                continue
            out = dest / name
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with out.open('xb') as f:
                f.write(tar.extractfile(m).read())
    base = dest / prefix
    if kind == 'realm':
        metadata = parse(base / 'metadata.txt', True)
        rules = list((base / 'rules').glob('rule-*.conf'))
        check(0 < len(rules) == int(metadata['RULES_COUNT']))
        for path in rules:
            check(path.name == 'rule-' + parse(path)['RULE_ID'] + '.conf')
    else:
        validate_dog(base)


def integer(value, low=0, high=2**64-1):
    check(type(value) is int and low <= value <= high)


def read_json(path):
    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs))
        return result

    def invalid(_):
        raise ValueError('invalid JSON number')

    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique, parse_constant=invalid)


def validate_dog(base):
    def load(name):
        return read_json(base / name)

    data = load('config.json')
    check(data['nftables']['family'] == 'inet' and data['nftables']['table_name'] == 'port_traffic_monitor')
    seen, counters, ids = set(), set(), set()
    check(isinstance(data['ports'], dict))
    for key, item in data['ports'].items():
        check(isinstance(item, dict) and type(item['enabled']) is bool)
        check(item.get('billing_mode', 'double') in ('single', 'double'))
        if key != '00':
            check(len(key) <= 2048)
            for member in key.split(','):
                start, _, end = member.partition('-')
                port(start)
                port(end if _ else start)
                a, b = int(start), int(end or start)
                check(a <= b and seen.isdisjoint(range(a, b+1)))
                seen.update(range(a, b+1))
            if 'counter_key' in item:
                ck = item['counter_key']
                check(re.fullmatch('[A-Za-z0-9_]{1,64}', ck) and ck not in counters)
                counters.add(ck)
            if 'rule_id' in item:
                integer(item['rule_id'], 1, 65535)
                check(item['rule_id'] not in ids)
                ids.add(item['rule_id'])
        q = item.get('quota', {})
        bw = item.get('bandwidth_limit', {})
        check(type(q.get('enabled', True)) is bool and type(bw.get('enabled', False)) is bool)
        check(re.fullmatch('unlimited|[0-9]{1,12}[mgt]b?', q.get('monthly_limit', 'unlimited'), re.I))
        check(re.fullmatch('unlimited|[0-9]{1,9}[kmg]bps', bw.get('rate', 'unlimited'), re.I))
        if q.get('reset_day') is not None:
            integer(q['reset_day'], 1, 31)
        if 'expiry' in item:
            import datetime
            datetime.date.fromisoformat(item['expiry']['expire_date'])
    for name, settings in data.get('notifications', {}).items():
        check(isinstance(settings, dict))
        status = settings.get('status_notifications', {})
        if name in ('telegram', 'webhook', 'wecom'):
            check(status.get('interval', '1h') in ('1m','15m','30m','1h','2h','6h','12h','24h'))
    if (base/'traffic_data.json').is_file():
        for key, item in load('traffic_data.json').items():
            check(key in data['ports'])
            integer(item['input'])
            integer(item['output'])
    if (base/'vps_traffic.json').is_file():
        vps = load('vps_traffic.json')
        for section in ('lifetime_raw', 'monthly'):
            for name, item in vps.get(section, {}).get('ifaces', {}).items():
                check(re.fullmatch('[a-zA-Z0-9._:-]{1,32}', name))
                integer(item['rx_bytes'])
                integer(item['tx_bytes'])



def main(mode, filename, *args):
    os.umask(0o077)
    path = Path(filename)
    if mode in ('rule', 'metadata'):
        items = parse(path, mode == 'metadata')
        for key in META if mode == 'metadata' else RULE:
            print(key + '=' + items.get(key, ''))
    elif mode in ('edit', 'create'):
        write_rule(path, args, mode == 'edit')
    elif mode == 'extract':
        safe_extract_tar(path, Path(args[0]), args[1])
    elif mode == 'ocr':
        validate_ocr(read_json(path))
    else:
        raise ValueError()


if __name__ == '__main__':
    try:
        main(*sys.argv[1:])
    except (ValueError, KeyError, TypeError, AttributeError, OSError, EOFError, tarfile.TarError):
        sys.exit('拒绝不安全或格式无效的配置')
