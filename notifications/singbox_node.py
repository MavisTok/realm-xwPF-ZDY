#!/usr/bin/env python3
"""233boy 节点管理和单入站迁移。只从已安装的本机配置解析节点，不接受用户提供的路径。"""
import copy
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

DOG = Path('/etc/port-traffic-dog')
SB = Path('/etc/sing-box')
SCRIPT = Path(__file__).resolve().parent.parent / 'port-traffic-dog.sh'


class Refused(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Refused(message)


def run(*args, data=None):
    return subprocess.run(args, input=data, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True, timeout=35).stdout


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()


def service_permissions(stream, path):
    # Only active service JSON shares the dedicated directory group. SSH keys,
    # paused nodes, temporary previews and dog configuration stay owner-only.
    if path == Path('/etc/realm/config.json') or (
            path.parent == Path('/etc/sing-box/conf') and path.suffix == '.json'):
        import grp
        service = 'realm' if path.parent.name == 'realm' else 'sing-box'
        gid = path.parent.stat().st_gid
        if gid and grp.getgrgid(gid).gr_name == service:
            os.fchown(stream.fileno(), 0, gid)
            os.fchmod(stream.fileno(), 0o640)


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            service_permissions(f, path)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()


def port_number(value):
    require(re.fullmatch('[1-9][0-9]{0,4}', value) and int(value) <= 65535,
            '仅支持 1–65535 的单端口。')
    return int(value)


def overlaps(key, port):
    for part in key.split(','):
        bounds = part.split('-')
        if int(bounds[0]) <= port <= int(bounds[-1]):
            return True
    return False


# 233boy 直连协议。gen 的参数只能来自此表，文件名和入站类型也必须匹配。
PROTOCOLS = {
    'reality': ('VLESS-REALITY', 'vless'), 'rh2': ('VLESS-HTTP2-REALITY', 'vless'),
    'hy2': ('Hysteria2', 'hysteria2'), 'tuic': ('TUIC', 'tuic'),
    'ss': ('Shadowsocks', 'shadowsocks'), 'trojan': ('Trojan', 'trojan'),
    'anytls': ('AnyTLS', 'anytls'), 'socks': ('Socks', 'socks'),
    'tcp': ('VMess-TCP', 'vmess'), 'ws': ('VMess-WS', 'vmess'),
    'http': ('VMess-HTTP', 'vmess'), 'quic': ('VMess-QUIC', 'vmess'),
}
OPERATIONS = {'add': '添加', 'pause': '暂停', 'resume': '恢复', 'delete': '删除'}


def paused_dir():
    return SB / '.traffic-dog-paused'


def scan():
    """按端口索引所有占用，包括不能编辑的入站和暂停保留的端口。"""
    records = {}
    paths = [SB / 'config.json']
    for folder in (SB / 'conf', paused_dir()):
        require(not folder.is_symlink(), '节点目录不能是符号链接。')
        if folder == paused_dir() and not folder.exists():
            continue
        require(folder.is_dir(), '找不到节点目录。')
        paths.extend(sorted(folder.glob('*.json')))
    for path in paths:
        require(path.is_file() and not path.is_symlink(), '配置缺失或为符号链接。')
        obj = json.loads(path.read_bytes())
        for inbound in obj.get('inbounds', []):
            port = inbound.get('listen_port')
            if port:
                records.setdefault(port, []).append((path, obj))
    return records


def direct_node(records, port):
    matches = records.get(port, [])
    require(len(matches) == 1, '找不到唯一对应的 sing-box 入站。')
    path, obj = matches[0]
    inbound = obj['inbounds'][0]
    require(path.parent != SB and len(obj['inbounds']) == 1 and
            inbound.get('tag') == path.name and
            any(path.name == f'{name}-{port}.json' and inbound.get('type') == kind
                for name, kind in PROTOCOLS.values()),
            '只支持 233boy 单端口直连配置，不支持域名反代或自定义标签。')
    return path, obj


def inventory(config):
    records = scan()
    result = []
    sockets = set()
    for line in run('ss', '-H', '-lntup').splitlines():
        fields = line.split()
        if len(fields) >= 5 and '"sing-box"' in line:
            sockets.add(fields[4].rsplit(':', 1)[-1])
    for port in sorted(records):
        try:
            path, obj = direct_node(records, port)
            addr = str(ipaddress.ip_address(obj['inbounds'][0]['listen']))
        except (Refused, KeyError, ValueError):
            continue
        result.append(dict(port=str(port), protocol=path.name.rsplit('-', 1)[0],
                           address=addr, paused=path.parent == paused_dir(),
                           listening=str(port) in sockets, monitored=str(port) in config['ports']))
    return result


def node_files(old, new):
    records = scan()
    path, obj = direct_node(records, old)
    require(path.parent == SB / 'conf', '节点已暂停，请先恢复。')
    require(new == old or new not in records, '目标端口已被使用或由暂停节点保留。')
    dest = path.with_name(path.name[:-len(f'{old}.json')] + f'{new}.json')
    require(dest == path or not os.path.lexists(dest), '目标配置已存在。')
    return path, dest, obj


def listening(port):
    return run('ss', '-H', '-lntup', 'sport', '=', ':' + str(port)).strip()


def endpoint(addr):
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        raise Refused('请输入本机 IPv4 或 IPv6 地址。') from None
    if not ip.is_unspecified:
        addresses = json.loads(run('ip', '-j', 'address', 'show'))
        require(any(a.get('local') == str(ip) for dev in addresses for a in dev.get('addr_info', [])),
                '该 IP 未配置在本机网卡上。')
    return str(ip)


def prepare(config, actor, since, old, new, address):
    source, target = port_number(old), port_number(new)
    ctl = config.get('notifications', {}).get('telegram', {}).get('control') or {}
    admin = actor is None or actor == ctl.get('admin_id')
    viewer = ctl.get('viewers', {}).get(actor, {})
    require((actor is None or (ctl.get('enabled') and ctl['since'] == since)) and old in config['ports'] and
            (admin or (old in viewer.get('ports', []) and old in viewer.get('editable', []) and address == '-')),
            '无权修改该节点。')
    item = config['ports'][old]
    if not admin:
        require(target >= 1024, '自助换端口仅限 1024–65535。')
        require(time.time() - item.get('last_node_change', 0) >= 300, '节点 5 分钟内仅允许自助迁移一次。')
    for key, other in config['ports'].items():
        if key not in (old, '00'):
            require(not overlaps(key, target) and other.get('rule_id') != target,
                    '目标不可用，请选择其他端口。')
    path, dest, obj = node_files(source, target)
    inbound = obj['inbounds'][0]
    addr = inbound['listen'] if address == '-' else endpoint(address)
    require(new != old or addr != inbound['listen'], '地址和端口未变化。')
    if new != old:
        require(not listening(target), '目标端口已被占用。')
    sockets = listening(source).splitlines()
    require(sockets and all('"sing-box"' in line for line in sockets), '源端口未由 sing-box 独占监听。')
    run('systemctl', 'is-active', '--quiet', 'sing-box')
    # 确认页绑定配置快照；返回给机器人的是摘要而非节点凭据。
    revision = hashlib.sha256(encode([item, obj, actor, old, new, address])).hexdigest()
    inbound.update(tag=dest.name, listen=addr, listen_port=target)
    return revision, path, dest, obj


def nft_plan(config, old, new):
    """按 handle 就地改选择器，原子保留顺序、双向计费倍数、命名计数器和 quota.used。"""
    item = config['ports'][old]
    key = item['counter_key']
    family, table = (config['nftables'][k] for k in ('family', 'table_name'))
    require(family == 'inet' and re.fullmatch(r'\w+', table) and re.fullmatch(r'\w+', key), '监控表不受支持。')
    dump = run('nft', '-n', '-a', 'list', 'table', family, table)
    names = {f'counter name "port_{key}_in"': 'in', f'counter name "port_{key}_out"': 'out',
             f'quota name "port_{key}_quota" drop': 'quota', f'drop comment "expiry_block_{key}"': 'expiry'}
    chain = None
    commands, seen = [], set()
    for line in dump.splitlines():
        heading = re.match(r'\s*chain (\w+) \{', line)
        if heading:
            chain = heading[1]
        if not any(name in line for name in names):
            continue
        rule = re.fullmatch(r'\s*(tcp|udp) ([ds]port) (\d+) (.*?)\s+# handle (\d+)\s*', line)
        require(rule and rule[3] == old and rule[4] in names and chain in ('input', 'output', 'forward'),
                '发现非标准 nft 规则，拒绝迁移。')
        proto, selector, _, suffix, handle = rule.groups()
        seen.add((names[suffix], chain, proto, selector))
        commands.append(f'replace rule {family} {table} {chain} handle {handle} {proto} {selector} {new} {suffix}')
    directions = [('out', 'output', 'sport')]
    if item.get('billing_mode', 'double') == 'double':
        directions.append(('in', 'input', 'dport'))
    for direction, base, selector in directions:
        for chain in (base, 'forward'):
            for proto in ('tcp', 'udp'):
                require((direction, chain, proto, selector) in seen, '源计数规则不完整。')
                if item['quota']['monthly_limit'] != 'unlimited':
                    require(('quota', chain, proto, selector) in seen, '源配额规则不完整。')
    expires = item.get('expiry', {}).get('expire_date')
    if expires and expires <= time.strftime('%Y-%m-%d', time.gmtime(time.time() + 28800)):
        for chain, selector in [('input', 'dport'), ('output', 'sport'), ('forward', 'dport'), ('forward', 'sport')]:
            for proto in ('tcp', 'udp'):
                require(('expiry', chain, proto, selector) in seen, '源到期规则缺失。')
    # 数值直接用 Python 整数保存，不用浮点数中转大流量计数。
    traffic = {'input': 0, 'output': 0, 'backup_time': time.strftime('%Y-%m-%dT%H:%M:%S%z')}
    for direction, base, _ in directions:
        match = re.search(r'\bcounter port_' + key + '_' + direction + r'\s*\{[^}]*?\bbytes\s+(\d+)', dump)
        require(match, '无法读取内核流量，已取消迁移。')
        traffic[base] = int(match[1])
    return '\n'.join(commands) + '\n', traffic


def moved_config(config, old, new):
    cfg = copy.deepcopy(config)
    item = cfg['ports'].pop(old)
    if item.get('name') == '端口 ' + old:
        item['name'] = '端口 ' + new
    item.update(rule_id=int(new), last_node_change=int(time.time()))
    cfg['ports'][new] = item
    ctl = cfg.get('notifications', {}).get('telegram', {}).get('control') or {}
    ctl.pop('panel', None)
    for user in ctl.get('viewers', {}).values():
        if old in user['ports']:
            for field in ('ports', 'editable'):
                if field in user:
                    user[field] = sorted(new if k == old else k for k in user[field])
            user.pop('panel', None)
    return cfg


def change_cron(data, old, new):
    # 仅改本项目该端口的任务，其他项目、端口组和同前缀端口不受影响。
    return re.sub(r'(?m)^(.* --reset-port )' + old + r'([ \t]+[^\n]*# 端口流量狗自动重置端口)' + old + r'$',
                  lambda m: m[1] + new + m[2] + new, data)


def restart(port):
    run('systemctl', 'restart', 'sing-box')
    for _ in range(15):
        time.sleep(0.3)
        sockets = listening(port).splitlines()
        if sockets and all('"sing-box"' in line for line in sockets):
            run('systemctl', 'is-active', '--quiet', 'sing-box')
            return
    raise Refused('重启后新端口未正常监听。')


def tc(action, port):
    run('/bin/bash', str(SCRIPT), '--node-tc', action, port)


def restore(path, original):
    if original is not None:
        write(path, original)
    elif path.exists():
        path.unlink()


def check_candidate(remove, add, data):
    with tempfile.TemporaryDirectory(dir=SB) as staging:
        for other in (SB / 'conf').glob('*.json'):
            if other != remove:
                write(Path(staging) / other.name, other.read_bytes())
        if add:
            write(Path(staging) / add.name, data)
        run(str(SB / 'bin/sing-box'), 'check', '-c', str(SB / 'config.json'), '-C', staging)


def snapshot(config):
    # python3 -I 不自动加载脚本所在目录。
    import importlib.util
    spec = importlib.util.spec_from_file_location('dog_maintenance', Path(__file__).with_name('maintenance.py'))
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    helper.D = DOG
    helper.snapshot(config)


def generate(proto, port):
    # 只调用 233boy 的 JSON 生成模式，不让外部脚本直接改配置或异步重启。
    name, kind = PROTOCOLS[proto]
    output = run('/bin/bash', str(SB / 'sh/sing-box.sh'), 'gen', proto, port, data='')
    obj = json.loads(output[output.index('{'):])
    require(set(obj) <= {'inbounds', 'outbounds'} and len(obj['inbounds']) == 1,
            '生成的配置包含额外设置。')
    inbound = obj['inbounds'][0]
    require(inbound.get('type') == kind and inbound.get('tag') == f'{name}-{port}.json'
            and inbound.get('listen_port') == int(port) and inbound.get('listen') == '::',
            '生成的节点与请求不一致。')
    users = inbound.get('users', [])
    if kind == 'shadowsocks':
        require(inbound.get('password'), '节点缺少密码。')
    else:
        require(len(users) == 1 and (users[0].get('uuid') or users[0].get('password')),
                '节点缺少认证信息。')
    return encode(obj)


def add_monitor(config, port, undo):
    """新节点上线前创建独立计数器，双向模式与 add_nftables_rules 一样每条匹配两次。"""
    nft = config['nftables']
    require(nft['family'] == 'inet' and nft['table_name'] == 'port_traffic_monitor', '非标准监控表。')
    table = 'inet port_traffic_monitor'
    key = 'n' + os.urandom(8).hex()
    config['ports'][port] = dict(
        enabled=True, name='端口 ' + port, remark='', billing_mode='double',
        bandwidth_limit=dict(enabled=False, rate='unlimited'),
        quota=dict(enabled=True, monthly_limit='unlimited'),
        counter_key=key, rule_id=int(port),
        created_at=time.strftime('%Y-%m-%dT%H:%M:%S+08:00', time.gmtime(time.time() + 28800)))
    commands = []
    for direction, base, selector in [('in', 'input', 'dport'), ('out', 'output', 'sport')]:
        counter = f'port_{key}_{direction}'
        commands.append(f'create counter {table} {counter}')
        for chain in (base, 'forward'):
            for proto in ('tcp', 'udp'):
                commands.extend([f'add rule {table} {chain} {proto} {selector} {port} counter name "{counter}"'] * 2)

    def remove():
        dump = run('nft', '-n', '-a', 'list', 'table', 'inet', nft['table_name'])
        deletes = []
        for line in dump.splitlines():
            heading = re.match(r'\s*chain (\w+) \{', line)
            if heading:
                chain = heading[1]
            if f'counter name "port_{key}_' in line:
                handle = int(line.rsplit('# handle ', 1)[1])
                deletes.append(f'delete rule {table} {chain} handle {handle}')
        deletes.extend(f'delete counter {table} port_{key}_{d}' for d in ('in', 'out'))
        run('nft', '-f', '-', data='\n'.join(deletes) + '\n')

    run('nft', '-f', '-', data='\n'.join(commands) + '\n')
    undo.append(remove)


def revoke_access(config, port):
    ctl = config.get('notifications', {}).get('telegram', {}).get('control') or {}
    viewers = ctl.get('viewers', {})
    for uid, viewer in list(viewers.items()):
        if port in viewer['ports']:
            viewer['ports'].remove(port)
            if port in viewer.get('editable', []):
                viewer['editable'].remove(port)
            viewer.pop('panel', None)
            if not viewer['ports']:
                del viewers[uid]
    ctl.pop('panel', None)


def lifecycle(config, actor, since, op, port, proto, expected):
    number = port_number(port)
    records = scan()
    item = config['ports'].get(port)
    if op == 'add':
        require(proto in PROTOCOLS, '请选择支持的直连协议。')
        require((SB / 'sh/sing-box.sh').is_file(), '未找到 233boy 节点脚本。')
        require(number not in records, '该端口已有节点或由暂停节点保留。')
        for k, other in config['ports'].items():
            if k not in ('00', port):
                require(not overlaps(k, number) and other.get('rule_id') != number, '端口与其他监控项冲突。')
        path, obj = None, None
        dest = SB / 'conf' / f'{PROTOCOLS[proto][0]}-{port}.json'
    else:
        require(op in OPERATIONS and proto == '-', '操作无效。')
        path, obj = direct_node(records, number)
        paused = path.parent == paused_dir()
        require(op == 'delete' or paused == (op == 'resume'), '节点状态已变化，请刷新。')
        dest = None if op == 'delete' else (SB / 'conf' if paused else paused_dir()) / path.name
    active = path is not None and path.parent == SB / 'conf'
    enable = op in ('add', 'resume')
    if dest:
        require(not os.path.lexists(dest), '目标配置已存在。')
    if active or enable:
        run('systemctl', 'is-active', '--quiet', 'sing-box')
        sockets = listening(number).splitlines()
        if active:
            require(sockets and all('"sing-box"' in line for line in sockets), '源端口未由 sing-box 独占监听。')
        else:
            require(not sockets, '端口已被占用。')
            if item is not None:
                require(item.get('enabled', True), '监控项未启用。')
                nft_plan(config, port, port)
    # 撤权也属于确认范围，避免清除预览后新授予的权限。
    control = config.get('notifications', {}).get('telegram', {}).get('control') or {}
    grants = sorted((uid, port in user.get('editable', []))
                    for uid, user in control.get('viewers', {}).items() if port in user['ports'])
    state = [actor, since, op, port, proto, item, str(path), obj, grants]
    revision = hashlib.sha256(encode(state)).hexdigest()
    if expected == 'preview':
        return revision
    require(expected == revision, '节点配置已变化，请重新确认。')
    original = path.read_bytes() if path else None
    require(not path or json.loads(original) == obj, '节点配置已变化。')
    if not active and not enable:  # 删除已暂停节点不触碰运行服务
        notice = '已删除暂停节点'
    else:
        notice = '已' + OPERATIONS[op] + '节点'
    undo = []
    restarted = False
    stage = '节点生成与配置检查'
    try:
        data = generate(proto, port) if op == 'add' else original
        if active or enable:
            check_candidate(path, dest if enable else None, data)
        updated = copy.deepcopy(config)
        new_monitor = op == 'add' and item is None
        if new_monitor:
            stage = '添加监控'
            add_monitor(updated, port, undo)
            nft_plan(updated, port, port)
        if op in ('add', 'delete'):
            revoke_access(updated, port)
        if updated != config:
            stage = '更新流量狗配置'
            cfg = DOG / 'config.json'
            before = cfg.read_bytes()
            require(json.loads(before) == config, '监控配置已变化。')
            write(cfg, encode(updated))
            undo.append(lambda: write(cfg, before))
        if new_monitor:
            stage = '保存监控快照'
            for filename in ('traffic_data.json', 'monitor.nft'):
                file = DOG / filename
                saved = file.read_bytes() if file.exists() else None
                undo.append(lambda p=file, b=saved: restore(p, b))
            snapshot(updated)
        stage = '切换节点文件'
        if enable:
            require(not listening(number), '新端口已被占用。')
        if path:
            require(path.read_bytes() == original, '节点文件已变化。')
        if dest:
            if op == 'pause':
                paused_dir().mkdir(mode=0o700, exist_ok=True)
            # 原子创建且禁止覆盖同名文件。
            with tempfile.NamedTemporaryFile(dir=dest.parent) as f:
                f.write(data)
                service_permissions(f, dest)
                f.flush()
                os.fsync(f.fileno())
                os.link(f.name, dest)
            undo.append(lambda: dest.unlink())
        if path:
            path.unlink()
            undo.append(lambda: write(path, original))
        if active or enable:
            stage = '重启与监听检查'
            restarted = True
            if enable:
                restart(port)
            else:
                restart_absent(port)
    except Exception as exc:
        errors = []
        for rollback in reversed(undo):
            try:
                rollback()
            except Exception as error:
                errors.append(error)
        if restarted:
            try:
                (restart if active else restart_absent)(port)
            except Exception as error:
                errors.append(error)
        if errors:
            raise Refused('回滚未完全成功，请立即检查配置、服务和监控规则。') from exc
        raise Refused(stage + '失败，已还原原配置。') from exc
    if op == 'add':
        return f'{notice} {port}，已关联监控。请在服务器执行 sb info {dest.name} 查看连接信息。'
    if op == 'delete':
        return f'{notice} {port}。已撤销该端口授权，保留原监控、限制和统计。'
    return f'{notice} {port}。原监控、限制及授权不变。'


def restart_absent(port):
    run('systemctl', 'restart', 'sing-box')
    time.sleep(0.6)
    run('systemctl', 'is-active', '--quiet', 'sing-box')
    require(not listening(port), '原端口仍在监听。')


def migrate(config, old, new, path, dest, obj):
    """持有 restore/config 锁。先检查整套配置，停服后切换计费规则，健康检查失败逆序补偿。"""
    original = path.read_bytes()
    cfg_file, usage_file, history_file = (DOG / p for p in ('config.json', 'traffic_data.json', 'reset_history.log'))
    updated = moved_config(config, old, new)
    limited = old != new and config['ports'][old]['bandwidth_limit']['enabled']
    undo = []
    stopped = False
    stage = '配置检查'
    try:
        # 先在私有目录中验证候选配置，避免检查失败时污染运行中的配置目录。
        check_candidate(path, dest, encode(obj))
        if old != new:
            stage = '计费与定时任务检查'
            batch, _ = nft_plan(config, old, new)
            run('nft', '-c', '-f', '-', data=batch)
            cron = run('crontab', '-l')
            next_cron = change_cron(cron, old, new)
            quota = config['ports'][old]['quota']
            if quota.get('reset_day') and quota['monthly_limit'] != 'unlimited':
                require(next_cron != cron, '未找到原定时重置任务。')
            require(not listening(new), '目标端口已被占用。')
        require(path.read_bytes() == original and (dest == path or not os.path.lexists(dest)), '节点配置已变化。')
        stage = '切换节点配置'
        if dest != path:
            stopped = True
            run('systemctl', 'stop', 'sing-box')
        write(dest, encode(obj))
        if dest != path:
            undo.append(lambda: restore(dest, None))
        undo.append(lambda: write(path, original))
        if dest != path:
            path.unlink()
            stage = '切换计费规则'
            batch, traffic = nft_plan(config, old, new)
            run('nft', '-f', '-', data=batch)
            # 回滚重新读取 handle；replace 后 handle 在不同 nft 版本上可能变化。
            undo.append(lambda: run('nft', '-f', '-', data=nft_plan(updated, new, old)[0]))
            stage = '更新流量备份及定时任务'
            backup = usage_file.read_bytes() if usage_file.exists() else None
            usages = json.loads(backup or b'{}')
            usages.pop(old, None)
            usages[new] = traffic
            undo.append(lambda: restore(usage_file, backup))
            write(usage_file, encode(usages))
            if history_file.exists():
                history = history_file.read_bytes()
                undo.append(lambda: write(history_file, history))
                write(history_file, history.replace(f'|{old}|'.encode(), f'|{new}|'.encode()))
            if next_cron != cron:
                require(run('crontab', '-l') == cron, '定时任务已变更。')
                def undo_cron():
                    current = run('crontab', '-l')
                    if current != cron:
                        require(current == next_cron, '定时任务已变更。')
                        run('crontab', '-', data=cron)
                undo.append(undo_cron)
                run('crontab', '-', data=next_cron)
            if limited:
                stage = '迁移限速'
                undo.append(lambda: tc('apply', old))
                tc('remove', old)
        undo.append(lambda: write(cfg_file, encode(config)))
        write(cfg_file, encode(updated))
        if limited:
            undo.append(lambda: tc('remove', new))
            tc('apply', new)
        stage = '重启与监听检查'
        stopped = True
        restart(new)
        if old != new:
            _, after = nft_plan(updated, new, old)
            require(all(after[d] >= traffic[d] for d in ('input','output')), '计数异常。')
        if (DOG / 'monitor.nft').exists():
            snapshot(updated)
    except Exception as exc:
        errors = []
        if stopped and stage == '重启与监听检查':
            try:
                run('systemctl', 'stop', 'sing-box')
            except Exception as error:
                errors.append(error)
        for rollback in reversed(undo):
            try:
                rollback()
            except Exception as error:
                errors.append(error)
        if stopped:
            try:
                restart(old)
            except Exception as error:
                errors.append(error)
        if errors:
            raise Refused('回滚未完全成功，请立即联系管理员检查服务、计费与限速。') from exc
        raise Refused(stage + '失败，已还原原配置。') from exc


def execute(actor, since, old, new, address, expected):
    with (DOG / '.restore.lock').open('a') as rules, (DOG / '.traffic.lock').open('a') as backup, \
            (DOG / 'config.json.lock').open('a') as cfg:
        fcntl.flock(rules, fcntl.LOCK_EX)
        fcntl.flock(backup, fcntl.LOCK_EX)
        fcntl.flock(cfg, fcntl.LOCK_EX)
        config = json.loads((DOG / 'config.json').read_bytes())
        if old in OPERATIONS or old == 'list':
            if actor is not None:
                ctl = config['notifications']['telegram']['control']
                require(ctl['enabled'] and ctl['since'] == int(since) and actor == ctl['admin_id'],
                        '仅管理员可操作节点。')
            if old == 'list':
                return json.dumps(inventory(config))
            return lifecycle(config, actor, int(since), old, new, address, expected)
        revision, path, dest, obj = prepare(config, actor, int(since), old, new, address)
        if expected == 'preview':
            return revision
        require(revision == expected, '节点配置已变化，请重新确认。')
        migrate(config, old, new, path, dest, obj)
        return f'节点已更新：{old} → {new}。已保留累计流量、配额与授权。请同步更新客户端。'


def menu():
    while True:
        print('\n233boy / sing-box 节点管理 · 仅列出支持的直连配置')
        nodes = json.loads(execute(None, 0, 'list', '-', '-', '-'))
        for item in nodes:
            state = '已暂停' if item['paused'] else ('监听中' if item['listening'] else '未监听')
            monitor = '已监控' if item['monitored'] else '未单独监控'
            print(f"{item['port']:>5}  {item['protocol']:<20} {item['address']}  {state}  {monitor}")
        print('1. 添加  2. 暂停  3. 恢复  4. 删除  5. 修改 IP / 端口  0. 返回')
        choice = input('请选择：').strip()
        if choice == '0':
            return
        if choice not in ('1', '2', '3', '4', '5'):
            continue
        if choice == '5':
            args = input('原端口 新端口 [本机监听 IP]：').split()
            if len(args) not in (2, 3):
                continue
            if len(args) == 2:
                args.append('-')
            prompt = '迁移节点 ' + ' → '.join(args)
        else:
            op = ('add', 'pause', 'resume', 'delete')[int(choice)-1]
            proto = '-'
            if op == 'add':
                print('  '.join(f'{k}={v[0]}' for k, v in PROTOCOLS.items()))
                proto = input('协议简称：').strip().lower()
            port = input('节点端口：').strip()
            args = [op, port, proto]
            prompt = OPERATIONS[op] + '节点 ' + port
            if op == 'add':
                prompt += f'（{proto}，监听 ::，沿用单端口监控或新建双向无限额监控，清除旧授权）'
            elif op == 'delete':
                prompt += '（永久删除节点凭据并撤销端口授权，保留监控、限制及统计）'
        try:
            rev = execute(None, 0, *args, 'preview')
            if input(f'{prompt}，可能重启整个 sing-box 服务。输入 YES 确认：') == 'YES':
                print(execute(None, 0, *args, rev))
        except Refused as exc:
            print(exc)


def main(*args):
    os.umask(0o077)
    if args == ('--menu',):
        menu()
    else:
        print(execute(*args))


if __name__ == '__main__':
    try:
        main(*sys.argv[1:])
    except Refused as e:
        print(e)
        sys.exit(1)
    except Exception:
        # 禁止把外部命令输出、配置文件或密钥发回 Telegram。
        print('操作失败，请检查 233boy 安装路径、配置格式和系统服务。')
        sys.exit(1)
