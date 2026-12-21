"""Safe subset of xwPF rules. Never source a rule or rebuild unrelated endpoints."""
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import time

from singbox_node import Refused, require, port_number, encode, write, restore, listening

ROOT = Path('/etc/realm')
SERVICES = {'start': '启动', 'stop': '停止', 'restart': '重启'}
RULES = {'create': '添加', 'edit': '编辑', 'enable': '启用', 'disable': '暂停', 'remove': '删除'}


def systemctl(*args):
    return subprocess.run(['systemctl', *args, 'realm.service'], text=True, capture_output=True, timeout=15)


def status():
    result = systemctl('show', '-p', 'LoadState,ActiveState,SubState,UnitFileState,ExecStart')
    props = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    if props.get('LoadState') != 'loaded':
        return {'state': 'missing'}
    state = 'retrying' if props.get('SubState') == 'auto-restart' else props.get('ActiveState', 'unknown')
    return {'state': state, 'boot': props.get('UnitFileState', ''),
            'standard': '/usr/local/bin/realm -c /etc/realm/config.json ' in props.get('ExecStart', '')}


def service(action):
    require(action in SERVICES and systemctl(action).returncode == 0, 'Realm 操作失败，请检查 systemctl status realm。')
    time.sleep(0.8)
    state = status()['state']
    require(state == ('inactive' if action == 'stop' else 'active'), 'Realm 未达到预期状态，请检查服务日志。')
    return 'Realm 已' + SERVICES[action] + '。'


def destination(host, port):
    port_number(port)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        require(len(host) <= 253 and not re.fullmatch(r'[0-9.]+', host) and all(
            re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', part)
            for part in host.split('.')), '目标须为有效域名或 IP。')
    else:
        require(ip.version == 4, '新增规则目前支持 IPv4 或域名。')
    return host + ':' + port


def create_rule(number, port, host, remote, proto):
    port_number(port)
    destination(host, remote)
    require(proto in ('both', 'tcp', 'udp'), '协议应为 both、tcp 或 udp。')
    created = datetime.now(timezone(timedelta(hours=8))).strftime('%F %T')
    return f'''RULE_ID={number}
RULE_NAME="中转"
RULE_ROLE="1"
SECURITY_LEVEL="standard"
LISTEN_PORT="{port}"
LISTEN_IP="0.0.0.0"
THROUGH_IP="::"
REMOTE_HOST="{host}"
REMOTE_PORT="{remote}"
TLS_SERVER_NAME=""
WS_PATH=""
WS_HOST=""
RULE_NOTE=""
ENABLED="true"
CREATED_TIME="{created}"
BALANCE_MODE="off"
TARGET_STATES=""
WEIGHTS=""
FAILOVER_ENABLED="false"
HEALTH_CHECK_INTERVAL="4"
FAILURE_THRESHOLD="2"
SUCCESS_THRESHOLD="2"
CONNECTION_TIMEOUT="3"
MPTCP_MODE="off"
PROXY_MODE="off"
PROTOCOL="{proto}"
'''.encode()


def parse(data):
    fields = {}
    for line in data.decode().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        match = re.fullmatch(r'([A-Z_0-9]+)=(?:"([^"]*)"|([0-9]+))', line)
        require(match and match[1] not in fields, '规则格式不兼容，请用 pf 检查。')
        fields[match[1]] = match[2] if match[2] is not None else match[3]
    require(fields.get('ENABLED') in ('true', 'false'), '缺少规则状态。')
    port_number(fields.get('LISTEN_PORT', ''))
    return fields


def endpoint(rule):
    require(rule.get('RULE_ROLE') == '1' and rule.get('SECURITY_LEVEL') == 'standard'
            and rule.get('THROUGH_IP', '') in ('', '::') and rule.get('FAILOVER_ENABLED', 'false') == 'false'
            and all(rule.get(key, 'off') == 'off' for key in ('BALANCE_MODE', 'PROXY_MODE', 'MPTCP_MODE'))
            and not rule.get('TARGET_STATES'), '复杂规则请使用 pf。')
    address = rule.get('LISTEN_IP') or '::'
    if address != '::':
        ipaddress.IPv4Address(address)
    result = {'listen': address + ':' + rule['LISTEN_PORT'],
              'remote': destination(rule['REMOTE_HOST'], rule['REMOTE_PORT'])}
    proto = rule.get('PROTOCOL', 'both')
    require(proto in ('tcp', 'udp', 'both'), '不支持的协议。')
    if proto != 'both':
        result['network'] = {'no_tcp': proto == 'udp', 'use_udp': proto == 'udp'}
    return result


def snapshot():
    folder = ROOT / 'rules'
    path = ROOT / 'config.json'
    require(not any(p.is_symlink() for p in (ROOT, folder, path)), '拒绝操作软链接。')
    raw = path.read_bytes()
    config = json.loads(raw)
    endpoints = config['endpoints']
    require(isinstance(endpoints, list), 'Realm 配置异常。')
    files, rules = {}, {}
    for item in sorted(folder.glob('rule-*.conf')):
        match = re.fullmatch(r'rule-([1-9][0-9]{0,9})\.conf', item.name)
        require(match and item.is_file() and not item.is_symlink(), '规则路径不兼容。')
        number = match[1]
        files[number] = item.read_bytes()
        rules[number] = parse(files[number])
        require(rules[number].get('RULE_ID') == number, '规则编号不一致。')
    return raw, config, files, rules


def editable(rule, rules, endpoints):
    port = rule['LISTEN_PORT']
    if sum(item['LISTEN_PORT'] == port for item in rules.values()) != 1:
        return False
    matches = [e for e in endpoints if e['listen'].rsplit(':', 1)[-1] == port]
    try:
        entry = endpoint(rule)
    except (Refused, ValueError, KeyError):
        return False
    return matches == ([entry] if rule['ENABLED'] == 'true' else [])


def describe(rule):
    entry = endpoint(rule)
    return f"{entry['listen']} → {entry['remote']} ({rule.get('PROTOCOL', 'both')})"


def edit_rule(data, rule, args):
    require(len(args) in (3, 4), '格式：监听端口 目标地址 目标端口 [tcp/udp/both]')
    port, host, remote = args[:3]
    port_number(port)
    destination(host, remote)
    proto = args[3] if len(args) == 4 else rule.get('PROTOCOL', 'both')
    require(proto in ('tcp', 'udp', 'both'), '协议应为 tcp、udp 或 both。')
    fields = dict(LISTEN_PORT=port, REMOTE_HOST=host, REMOTE_PORT=remote, PROTOCOL=proto)
    require(any(rule.get(k) != v for k, v in fields.items()), '规则没有变化。')
    for key, value in fields.items():
        line = f'{key}="{value}"'.encode()
        if key in rule:
            data = re.sub(b'^' + key.encode() + rb'=.*$', line, data, flags=re.M)
        else:
            data = data.rstrip(b'\n') + b'\n' + line + b'\n'
    return data


def handle(action, args, expected):
    with (ROOT.parent / '.dog-realm.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = status()
        if info['state'] == 'missing' and action == 'realm':
            return info
        require(info['state'] in ('active', 'inactive', 'failed', 'retrying'), '请先检查 Realm 安装或等待服务状态稳定。')
        if action in SERVICES:
            digest = ''
            if info['standard'] and action != 'stop':
                contents = (ROOT / 'config.json').read_bytes()
                require(json.loads(contents)['endpoints'], '请先添加或启用一条转发规则。')
                digest = hashlib.sha256(contents).hexdigest()
            revision = hashlib.sha256(encode([info, action, digest])).hexdigest()
            if expected == 'preview':
                return {'revision': revision, 'summary': SERVICES[action] + ' Realm 服务，可能中断全部转发。'}
            require(expected == revision, '服务状态已变化，请刷新。')
            return {'done': service(action)}
        try:
            require(info['standard'], '非标准服务。')
            raw, config, files, rules = snapshot()
            endpoints = config['endpoints']
            require(all(isinstance(e.get('listen'), str) for e in endpoints), '端点格式不兼容。')
            # 原生 Realm 的未托管端点在 pf 下次全量生成时会丢失，不混入 xwPF 规则。
            managed = {r['LISTEN_PORT'] for r in rules.values() if r['ENABLED'] == 'true'}
            require({e['listen'].rsplit(':', 1)[-1] for e in endpoints} == managed,
                    '存在未托管端点，请使用 pf 检查。')
        except (OSError, ValueError, KeyError, AttributeError, TypeError, Refused):
            require(action == 'realm', '配置不兼容，请使用 pf。')
            return dict(info, readonly=True)
        if action == 'realm':
            rows = []
            for key in sorted(rules, key=int):
                rule = rules[key]
                ok = editable(rule, rules, endpoints)
                rows.append(dict(id=key, active=rule['ENABLED'] == 'true', editable=ok,
                                 text=describe(rule) if ok else rule['LISTEN_PORT'] + ' · 请用 pf 管理'))
            return dict(info, rules=rows, endpoints=len(endpoints))
        require(action in RULES, '不支持的规则操作。')
        old = None
        if action == 'create':
            require(len(args) == 4, '请填写监听端口、目标地址、目标端口和协议。')
            key = str(max(map(int, rules), default=0) + 1)
            data = create_rule(key, *args)
            rule = parse(data)
            port = rule['LISTEN_PORT']
        else:
            require(args and (action == 'edit' or len(args) == 1), '请指定一个规则编号。')
            key = args[0]
            require(key in rules and editable(rules[key], rules, endpoints), '规则已变化或需使用 pf 管理。')
            old = rules[key]
            active = old['ENABLED'] == 'true'
            if action == 'edit':
                data = edit_rule(files[key], old, args[1:])
            else:
                require(action == 'remove' or active == (action == 'disable'), '规则状态已变化。')
                data = None if action == 'remove' else re.sub(
                    rb'^ENABLED=.*$', b'ENABLED="false"' if active else b'ENABLED="true"', files[key], flags=re.M)
            rule = parse(data) if data else old
            port = rule['LISTEN_PORT']
        was_enabled = old is not None and old['ENABLED'] == 'true'
        adding = data is not None and rule['ENABLED'] == 'true'
        if was_enabled:
            endpoints.remove(endpoint(old))
        if action in ('create', 'edit'):
            require(not any(k != key and r['LISTEN_PORT'] == port for k, r in rules.items()) and
                    not any(e['listen'].rsplit(':', 1)[-1] == port for e in endpoints), '监听端口已配置。')
        if adding:
            if not was_enabled or old['LISTEN_PORT'] != port:
                require(not listening(port), '监听端口已被占用。')
            endpoints.append(endpoint(rule))
            config.setdefault('network', {'no_tcp': False, 'use_udp': True})
        versions = {k: hashlib.sha256(data_bytes).hexdigest() for k, data_bytes in files.items()}
        revision = hashlib.sha256(encode([info, action, args, raw.decode(), versions])).hexdigest()
        running = info['state'] in ('active', 'retrying')
        reload_needed = running and (adding or was_enabled)
        # Realm 2.9 在没有端点时会正常退出，Restart=always 随后会反复拉起空服务。
        stop_empty = reload_needed and not endpoints
        if expected == 'preview':
            note = '将重启 Realm，现有转发会短暂中断。' if reload_needed else '不改变服务运行状态。'
            if stop_empty:
                note = '最后一个端点将移除，同时停止 Realm。重新启用后请手动启动。'
            detail = describe(rule)
            if action == 'edit':
                detail = f'原 {describe(old)}\n新 {detail}' + ('' if adding else '（保持暂停）')
            return {'revision': revision, 'summary': f'{RULES[action]}规则 #{key} · {detail}\n{note}'}
        require(expected == revision, '配置已变化，请刷新后重新确认。')
        folder = ROOT / 'rules'
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / f'rule-{key}.conf'
        current, _, current_files, _ = snapshot()
        require((current, current_files) == (raw, files), '配置已变化，请刷新。')
        try:
            restore(path, data)
            write(ROOT / 'config.json', encode(config))
            if reload_needed:
                service('stop' if stop_empty else 'restart')
                require(('"realm"' in listening(port)) == adding, '监听状态异常。')
                if action == 'edit' and old['LISTEN_PORT'] != port:
                    require('"realm"' not in listening(old['LISTEN_PORT']), '原端口仍在监听。')
        except Exception as error:
            try:
                restore(path, files.get(key))
                write(ROOT / 'config.json', raw)
                if reload_needed:
                    service('restart' if json.loads(raw)['endpoints'] else 'stop')
            except Exception as rollback:
                raise Refused('回滚未完成，请立即检查 Realm 配置和服务。') from rollback
            raise Refused('应用失败，已恢复原配置。') from error
        note = '已停止空服务。' if stop_empty else '服务未运行，请按需启动。' if not running else ''
        return {'done': f'已{RULES[action]}规则 #{key}。' + note}
