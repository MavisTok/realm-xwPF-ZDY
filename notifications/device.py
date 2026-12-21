"""Root-only dog device registry, fixed SSH agent protocol and admin panels."""
import fcntl
import hashlib
import html
import ipaddress
import json
import os
import select
import time
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys

# Installed modules share a root-owned release directory, including under python -I.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import singbox_node as node
from singbox_node import Refused, require
import realm_control as realm
import pairing
import upgrade

DOG = node.DOG
NAME = r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,23}'
HOST = r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,252}'
DIGEST = r'[0-9a-f]{64}'
USAGE = 'dog device list | add <名称> <SSH 主机> [端口] | check <名称> | remove <名称> | unjoin <授权编号>'
ERROR = '请求失败，请检查目标机服务、配置及版本。若刚才确认了操作，请先刷新核对结果。'


def read(path):
    return json.loads(path.read_bytes())


def machine():
    return hashlib.sha256(b'dog-device-v1:' + Path('/etc/machine-id').read_bytes().strip()).hexdigest()


def registry():
    path = DOG / 'devices.json'
    return read(path) if path.exists() else {}


def usage(config):
    dump = node.run('nft', '-n', 'list', 'table', 'inet', 'port_traffic_monitor')
    counters = dict(re.findall(r'counter port_(\w+)\s*\{[^}]*?bytes\s+(\d+)', dump))
    rows = []
    for port, item in config['ports'].items():
        if port == '00':
            continue
        key = item.get('counter_key', port)
        dirs = ['out', 'in'] if item.get('billing_mode', 'double') == 'double' else ['out']
        try:
            total = sum(int(counters[key + '_' + d]) for d in dirs)
            value = f'{total / (1024**2):,.2f} MiB'
        except KeyError:
            value = '无计数'
        rows.append(f"{port[:48]} · {value} · {item.get('remark', '')[:40]}")
    return rows


def agent(request, forced_key=None, pending=False):
    action, args, expected, target = request
    require(isinstance(action, str) and isinstance(args, list) and len(args) <= 5 and
            all(isinstance(x, str) and re.fullmatch(r'[A-Za-z0-9.:-]{1,253}', x) for x in args)
            and (expected == 'preview' or re.fullmatch(DIGEST, expected)), '请求格式无效。')
    require(target == machine() or (target == '' and action == 'info'), '设备身份已变化，请重新登记。')
    require(not pending or action in ('info', 'activate'), '临时授权仅用于验证和接入。')
    if action == 'version' or action in upgrade.TASKS:
        require(not args, '维护任务不接受额外参数。')
        return upgrade.handle(action, expected)
    if action in ('activate', 'revoke'):
        require(forced_key and args == [forced_key], '只能修改当前接入密钥的授权。')
        pairing.authorize(action, forced_key)
        return {'key_id': forced_key}
    if action == 'info':
        config = read(DOG / 'config.json')
        data = DOG / 'vps_traffic.json'
        ifaces = read(data).get('monthly', {}).get('ifaces', {}) if data.exists() else {}
        total = sum(i['rx_bytes'] + i['tx_bytes'] for i in ifaces.values())
        return dict(machine=machine(), host=socket.gethostname(), realm=realm.status()['state'],
                    ports=len(set(config['ports']) - {'00'}), gib=round(total / 2**30, 3))
    if action == 'traffic':
        return {'rows': usage(read(DOG / 'config.json'))}
    if action == 'nodes':
        require((node.SB / 'conf').is_dir(), '目标机缺少 233boy 节点目录，请在该机执行 dog --install-233boy。')
        return {'rows': node.inventory(read(DOG / 'config.json'))}
    if action in node.OPERATIONS:
        if action == 'add':
            port, proto = args
        else:
            port, = args
            proto = '-'
        result = node.execute(None, 0, action, port, proto, expected)
        if expected == 'preview':
            note = '删除会撤销授权并保留监控。' if action == 'delete' else ''
            return dict(revision=result, summary=node.OPERATIONS[action] + '节点 ' + ' '.join(args) +
                        '\n' + note + '可能重启整个 sing-box 服务。')
        return dict(done=result)
    require(action == 'realm' or action in realm.SERVICES or action in realm.RULES, '未知设备操作。')
    return realm.handle(action, args, expected)


def read_line(stream, limit, deadline):
    data = bytearray()
    while len(data) <= limit:
        left = deadline - time.monotonic()
        require(left > 0 and select.select([stream], [], [], left)[0], '设备通信超时。')
        block = os.read(stream.fileno(), min(65536, limit + 1 - len(data)))
        if not block:
            break
        data.extend(block)
        if b'\n' in block:
            break
    require(0 < len(data) <= limit, '设备消息为空或过长。')
    return data


def ssh_request(argv, payload, timeout):
    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            proc.stdin.write(payload)
            proc.stdin.close()
            data = read_line(proc.stdout, 1024 * 1024, deadline)
            proc.stdout.close()
            if proc.wait(timeout=max(0, deadline - time.monotonic())):
                raise OSError('SSH failed')
            return data
        finally:
            if proc.poll() is None:
                proc.kill()


def remote_allowed():
    require(not os.path.lexists(DOG / '.remote-locked'), '该机已锁定远程管理，请在服务器检查 dog security。')


def call(device, action, args=None, expected='preview'):
    request = [action, args or [], expected, device.get('machine', '') if device else machine()]
    if not device:
        return agent(request)
    host, port = device['host'], device['port']
    if ':' in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise Refused('IPv6 地址无效，端口请单独填写。') from None
        require('%' not in host, '不支持接口名。')
    else:
        require(re.fullmatch(HOST, host), 'SSH 主机无效。')
    ssh = ['ssh', '-F', '/dev/null', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=5',
           '-oClearAllForwardings=yes', '-oForwardAgent=no', '-oForwardX11=no', '-oControlPath=none',
           '-oUpdateHostKeys=no', '-oPermitLocalCommand=no', '-oPreferredAuthentications=publickey',
           '-oPasswordAuthentication=no', '-oKbdInteractiveAuthentication=no', '-l', 'root']
    if device.get('key_id'):
        ssh.extend(pairing.options(DOG, device['key_id']))
    if port:
        ssh.extend(['-p', str(node.port_number(port))])
    ssh.extend(['--', host, '/usr/local/bin/dog --device-agent'])
    try:
        response = json.loads(ssh_request(ssh, json.dumps(request).encode() + b'\n',
                                          35 if expected != 'preview' else 12))
        require(isinstance(response, dict), '设备回复格式错误。')
        if 'error' in response:
            if action in (*upgrade.TASKS, 'version', 'edit') and response['error'] == '未知设备操作。':
                raise Refused('目标机版本过旧，请先在该机执行 dog update --dog-only。')
            raise Refused(clean(response['error']))
        require(isinstance(response.get('result'), dict), '设备回复格式错误。')
        return response['result']
    except (ValueError, OSError, KeyError, RecursionError, subprocess.SubprocessError) as error:
        raise Refused('设备连接失败，请检查 SSH 主机密钥、授权和 dog 版本。若已确认操作，请先刷新核对结果。') from error


def forget(name, binding=None):
    with (DOG / '.devices.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        devices = registry()
        require(name in devices and (binding is None or binding == devices[name]['binding']),
                '登记信息已变化，请重新选择。')
        item = devices.pop(name)
        token = item.get('key_id')
        result = '已移除登记。远端服务和手动配置的 SSH 授权保持不变。'
        if token:
            try:
                response = call(item, 'revoke', [token])
                require(response.get('key_id') == token, '未确认撤销。')
                result = '已移除设备并撤销专用 SSH 授权。'
            except (Refused, AttributeError):
                result = f'已移除登记和本机专用密钥。远端未确认撤销，请在目标机运行 dog device unjoin {token}'
        node.write(DOG / 'devices.json', node.encode(devices))
        if token:
            pairing.remove(DOG, token)
        return result


def manage(cmd='list', name='', host='', port=''):
    if cmd == 'join' and not port:
        pairing.join(name, host)
        return
    if cmd == 'unjoin' and not host and not port:
        pairing.authorize('revoke', name)
        print('已撤销授权', name)
        return
    if cmd == 'list':
        print('local · 本机')
        for alias, item in registry().items():
            print(alias, item['host'], item['port'] or 'SSH 默认端口')
        return
    require(re.fullmatch(NAME, name) and name != 'local', USAGE)
    if cmd == 'remove' and not host and not port:
        print(name, forget(name))
        return
    if cmd == 'check' and not host and not port:
        devices = registry()
        require(name in devices, '未登记的设备。')
        print(name, '在线', clean(call(devices[name], 'info')['host']))
        return
    require(cmd == 'add', USAGE)
    with (DOG / '.devices.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        devices = registry()
        register(devices, name, host, port)
        print('已登记', name)


def register(devices, name, host, port, token=None):
    # Caller holds .devices.lock. Verify the actual SSH agent before saving anything.
    require(name not in devices, '名称已存在，请先移除旧设备。')
    item = dict(host=host, port=port, binding=secrets.token_hex(8))
    if token:
        item['key_id'] = token
    info = call(item, 'info')
    require(re.fullmatch(DIGEST, info['machine']), '设备验证失败。')
    item['machine'] = info['machine']
    if token:
        response = call(item, 'activate', [token])
        require(response['key_id'] == token, '设备授权未生效。')
    devices[name] = item
    node.write(DOG / 'devices.json', node.encode(devices))
    return item


def enroll(command, values):
    with (DOG / '.devices.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        devices = registry()
        pairing.cleanup(DOG, devices)
        if command == 'begin':
            require(len(values) in (2, 3), '请输入设备名、主机和可选端口，例如 hk 192.0.2.10 22。')
            name, host, *ports = values
            require(re.fullmatch(NAME, name) and name != 'local', '设备名应为 1–24 位英文、数字、下划线或连字符，首位用字母或数字。')
            require(name not in devices, '名称已存在，请更换名称。')
            port = str(node.port_number(ports[0])) if ports else ''
            try:
                host = str(ipaddress.ip_address(host))
                require('%' not in host, '不支持带接口名的地址。')
            except ValueError:
                require(len(host) <= 253 and not re.fullmatch(r'[0-9.]+', host) and
                        all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?', part)
                            for part in host.split('.')), '请输入 IP、域名，不要填写账号和密码。')
            token, script = pairing.begin(DOG, name, host, port)
            # Telegram copy_text accepts at most 256 characters. Use a copyable
            # preformatted block for the longer, verified online installer.
            online = script.startswith("bash ")
            hint = (
                "复制下方整段命令，在目标机 root 终端执行。将自动下载、校验并安装流量狗，缺少升级目标时自动设置。"
                if online
                else "主控没有可信发布目标。请先在目标机安装流量狗，再复制接入命令到 root 终端执行。"
            )
            rows = [] if online else [[["📋 复制接入命令", None, script]]]
            result = panel(
                f"➕ {name} · {host} · SSH {port or '默认端口'}\n{hint}\n\n"
                + (
                    f"<pre>{html.escape(script, quote=False)}</pre>"
                    if online
                    else script
                )
                + "\n\n5 分钟内将终端输出的 DOG1. 整行发回这里，即确认添加。只复制自己目标机的配对码。\n"
                "推荐 DOG1 专用受限密钥。已有 SSH 授权没有强制命令隔离，可能授予完整 root 权限。",
                rows
                + [
                    [["已有 SSH 授权，直接添加", "fleet existing " + token]],
                    [["取消接入", "fleet abandon " + token]],
                ],
                "receipt",
                token,
            )
            return {**result, "command_block": online}
        token = values[0]
        context = pairing.pending(DOG, token)
        name = context['name']
        if command == 'abandon':
            pairing.remove(DOG, token)
            return panel('已取消接入。临时 SSH 授权会自动过期。', [])
        try:
            if command == 'pair':
                require(len(values) == 2, '请只发送 DOG1. 开头的完整配对码。')
                pairing.pin(DOG, token, values[1])
            else:
                require(command == 'existing', '无效接入请求。')
            item = register(devices, name, context['host'], context['port'], token if command == 'pair' else None)
        except Refused as error:
            return panel(f'⚠️ {name} · {error}\n有效期内可重新发送目标机配对码，或取消后重试。',
                         [[['取消接入', 'fleet abandon ' + token]]], 'receipt', token)
        if command == 'existing':
            pairing.remove(DOG, token)
        else:
            (pairing.directory(DOG, token) / 'pending.json').unlink(missing_ok=True)
        return panel(f'✅ {name} 已连接并添加。', [[['打开设备', 'fleet info ' + name + '@' + item['binding']]]])


def clean(value):
    return ''.join(c for c in str(value) if c.isprintable())[:320]


def panel(text, rows, pending='', target=''):
    return dict(text=text, rows=rows + [[['🖥 设备列表', 'fleet list'], ['🏠 本机主页', 'home']]],
                pending=pending, target=target)


def paginate(items, page, route):
    count = max(1, (len(items) + 5) // 6)
    current = max(0, min(int(page), count - 1))
    buttons = [[title, route + ' ' + str(i)] for title, i in
               [('◀ 上页', current-1), [f'刷新 {current+1}/{count}', current], ['下页 ▶', current+1]]
               if 0 <= i < count]
    return items[current*6:current*6+6], buttons


def realm_command(words):
    """Chat supplies only a device name, action and values. Commits are panel-only."""
    operations = {'add': 'create', 'edit': 'edit', 'delete': 'remove', 'pause': 'disable',
                  'resume': 'enable', 'install': 'install-realm', 'start': 'start',
                  'stop': 'stop', 'restart': 'restart', 'list': 'realm'}
    target = 'local'
    if words and (words[0] not in operations or words[0] in registry()):
        target, *words = words
        require(re.fullmatch(NAME, target), '设备名称无效，请使用 /devices。')
    if not words:
        return render('realm', target)
    verb, *args = words
    action = operations.get(verb)
    if action == 'realm' and not args:
        return render('realm', target)
    if action == 'create' and not args:
        return render('askrule', target)
    if action == 'edit' and len(args) == 1:
        return render('askedit', target, *args)
    counts = {'create': (3, 4), 'edit': (4, 5), 'remove': (1,), 'enable': (1,), 'disable': (1,)}
    require(action and action != 'realm' and len(args) in counts.get(action, (0,)),
            '用法：/realm [设备名] add 8443 example.org 443 tcp，或 /realm [设备名] pause 1。详见 /help。')
    return render('preview', target, action, *args)


def render(command, ref='local', *args):
    if command == 'realmcmd':
        return realm_command([ref, *args])
    devices = registry()
    if command == 'list':
        names = ['local'] + sorted(devices)
        items, nav = paginate(names, args[0] if args else 0, 'fleet list local')
        rows = []
        for key in items:
            link = key if key == 'local' else key + '@' + devices[key]['binding']
            row = [['🏠 本机' if key == 'local' else '🖥 ' + key, 'fleet info ' + link],
                   ['🔀 Realm', 'fleet realm ' + link]]
            if key != 'local':
                row.append(['移除', 'fleet forget ' + link])
            rows.append(row)
        rows.extend([nav, [['➕ 添加设备', 'fleet guide'], ['🏠 本机主页', 'home']]])
        return dict(text=f'🖥 设备管理 · 共 {len(names)} 台\n点击设备查看状态，或直接管理 Realm。', rows=rows,
                    pending='', target='')
    if command == 'guide':
        return panel('➕ 添加设备\n发送 设备名 IP或域名 [SSH端口]，例如 hk 192.0.2.10 22。\n'
                     '机器人将生成一键接入命令。不要发送密码、私钥或 Bot Token。', [], 'askdevice')
    if command in ('begin', 'pair', 'existing', 'abandon'):
        return enroll(command, [ref, *args])
    name, _, binding = ref.partition('@')
    require(ref == 'local' or name in devices and re.fullmatch(NAME, name), '设备未登记，请使用 /devices。')
    device = devices.get(name)
    if device:
        require(not binding or binding == device['binding'], '设备已重新登记，请从 /devices 重新选择。')
        ref = name + '@' + device['binding']
    title = '🖥 ' + ('本机' if name == 'local' else name) + ' · '

    def route(action, *values):
        return ' '.join(('fleet', action, ref, *values))

    back = [['↩ 设备详情', route('info')]]
    if command in ('forget', 'detach'):
        require(device and binding, '无法移除本机。')
        if command == 'forget':
            message = '移除设备并撤销专用 SSH 密钥？' if device.get('key_id') else '确认移除设备？手动 SSH 授权仍保留。'
            return panel(title + message,
                         [[['取消', 'fleet list'], ['确认移除', route('detach')]]])
        return panel(title + forget(name, binding), [])
    states = {'missing': '未安装或不可用', 'active': '运行中', 'inactive': '已停止', 'failed': '启动失败',
              'retrying': '自动重试中'}
    if command == 'info':
        info = call(device, command)
        return panel(title + clean(info['host']) + f"\n整机本期收发 {float(info['gib']):g} GiB · 监控 {int(info['ports'])} 项"
                     + '\nRealm ' + states.get(info['realm'], '状态未知'),
                     [[['📊 端口流量', route('traffic')], ['🌐 节点管理', route('nodes')]],
                      [['🔀 Realm 管理', route('realm')], ['🔄 刷新', route('info')]],
                      [['⬆️ 程序升级', route('preview', 'upgrade')], ['版本与进度', route('version')]]])
    if command == 'version':
        result = call(device, 'version')
        lines = '\n'.join(clean(s) for s in result['text'].splitlines()[:3])
        rows = [[['刷新进度', route('version')], ['Realm 管理', route('realm')]]]
        if not result['running']:
            rows.append([['⬆️ 程序升级', route('preview', 'upgrade')]])
        return panel(title + lines, rows + [back])
    if command == 'askedit':
        require(len(args) == 1 and re.fullmatch(r'[1-9][0-9]{0,9}', args[0]), '请指定有效的规则编号。')
        return panel(title + f'编辑 Realm 规则 #{args[0]}\n发送 监听端口 目标地址 目标端口 [协议]\n'
                     '示例 9443 example.org 443 tcp\n省略协议将保留原值，暂停的规则仍保持暂停。',
                     [[['取消', route('realm')]]], 'askedit', ref + ':' + args[0])
    if command in ('askrule', 'asknode'):
        rule = command == 'askrule'
        msg = ('添加 Realm 中转\n发送 监听端口 目标地址 目标端口 [tcp/udp/both]\n例如 8443 example.org 443 tcp\n'
               '监听全部 IPv4 地址，默认 TCP + UDP。' if rule else
               '添加节点\n发送 协议 端口，例如 reality 10001 或 hy2 10002。')
        return panel(title + msg + '\n请在 5 分钟内输入。', [back], command, ref)
    if command in ('preview', 'commit'):
        expected = 'preview'
        if command == 'commit':
            expected, *args = args
            require(re.fullmatch(DIGEST, expected), '确认已失效。')
        action, *values = args
        is_node = action in node.OPERATIONS
        require(is_node or action in upgrade.TASKS or action in realm.SERVICES or action in realm.RULES, '无效操作。')
        require(all(re.fullmatch(r'[A-Za-z0-9.:-]{1,253}', x) for x in values), '参数包含不支持的字符。')
        if action == 'edit':
            require(len(values) in (4, 5), '请输入规则编号、监听端口、目标地址、目标端口和可选协议。')
        if action == 'create':
            require(len(values) in (3, 4), '示例：8443 example.org 443 tcp')
            if len(values) == 3:
                values.append('both')
        if action == 'add':
            require(len(values) == 2, '示例：reality 10001')
            if command == 'preview':
                values.reverse()
        result = call(device, action, values, expected)
        target = route('nodes' if is_node else 'realm')
        if action in upgrade.TASKS:
            target = route('realm' if action == 'install-realm' else 'info')
            if command == 'commit':
                return panel(title + clean(result['done']), [[['查看进度', route('version')]], back])
        if command == 'commit':
            return panel(title + clean(result['done']), [[['查看结果', target]], back])
        revision = result['revision']
        require(re.fullmatch(DIGEST, revision), '预览无效。')
        summary = '\n'.join(clean(s) for s in result['summary'].splitlines()[:3])
        return panel(title + '⚠️ 请确认\n' + summary,
                     [[['取消', target], ['确认执行', route('commit', revision, action, *values)]]])
    require(command in ('realm', 'traffic', 'nodes'), '无效的设备页面。')
    info = call(device, command)
    page = args[0] if args else 0
    rows = []
    if command == 'realm':
        state = info['state']
        text = title + 'Realm · ' + states.get(state, '状态未知')
        if state == 'missing':
            return panel(text + '\n可在全新环境中安装 xwPF 和 Realm。',
                         [[['安装 Realm', route('preview', 'install-realm')], ['刷新', route('realm')]], back])
        actions = ('restart', 'stop') if state in ('active', 'retrying') else ('start',)
        rows.append([[realm.SERVICES[a] + ' Realm', route('preview', a)] for a in actions])
        text += '\n开机状态 ' + clean(info['boot'])
        if info.get('readonly'):
            return panel(text + '\n配置非标准或无法读取，规则请用 pf 管理。', rows + [back])
        rules = info['rules']
        text += f"\n规则 {len(rules)} 条 · 配置端点 {int(info['endpoints'])} 个"
        rows.append([['➕ 添加中转', route('askrule')]])
        items, nav = paginate(rules, page, route(command))
        for item in items:
            key = str(int(item['id']))
            text += '\n' + ('🟢' if item['active'] else '⏸') + ' #' + key + ' ' + clean(item['text'])
            if item['editable']:
                action = 'disable' if item['active'] else 'enable'
                rows.append([[realm.RULES[action] + ' #' + key, route('preview', action, key)],
                             ['编辑 #' + key, route('askedit', key)],
                             ['删除 #' + key, route('preview', 'remove', key)]])
    else:
        items, nav = paginate(info['rows'], page, route(command))
        text = title + ('端口流量' if command == 'traffic' else '直连节点') + f" · 共 {len(info['rows'])} 项"
        if command == 'nodes':
            rows.append([['➕ 添加节点', route('asknode')]])
        for item in items:
            if command == 'traffic':
                text += '\n' + clean(item)
                continue
            port = str(node.port_number(item['port']))
            action = 'resume' if item['paused'] else 'pause'
            state = '暂停' if item['paused'] else '监听中' if item['listening'] else '未监听'
            text += f"\n{port} · {clean(item['protocol'])} · {state}"
            rows.append([[node.OPERATIONS[action] + ' ' + port, route('preview', action, port)],
                         ['删除 ' + port, route('preview', 'delete', port)]])
    return panel(text, rows + [nav, back])


def main(mode, *args):
    if mode == 'cleanup':
        with (DOG / '.devices.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            pairing.cleanup(DOG, registry())
        return
    if mode == 'device':
        try:
            manage(*args)
        except Refused as error:
            sys.exit(str(error))
        except (TypeError, ValueError, KeyError, OSError, subprocess.SubprocessError):
            sys.exit(USAGE)
        return
    try:
        if mode == '--device-agent':
            remote_allowed()
            line = read_line(sys.stdin.buffer, 2048, time.monotonic() + 5)
            request = json.loads(line)
            require(isinstance(request, list) and len(request) == 4, '请求格式无效。')
            # 每台机器一次只处理一条入站管理请求，慢客户端不占执行锁。
            with (DOG / '.agent.lock').open('a') as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Refused('设备正忙，请稍后重试。') from None
                remote_allowed()
                response = {'result': agent(request, args[0] if args else None, len(args) > 1)}
        elif mode == 'panel':
            remote_allowed()
            actor, since, *command = args
            ctl = read(DOG / 'config.json')['notifications']['telegram']['control']
            require(ctl['enabled'] and ctl['admin_id'] == actor and ctl['since'] == int(since), '需要管理员权限。')
            response = render(*command)
        else:
            sys.exit(1)
    except (Refused, OSError, ValueError, KeyError, IndexError, AttributeError, TypeError, RecursionError, subprocess.SubprocessError) as error:
        message = str(error) if isinstance(error, Refused) else ERROR
        if mode == '--device-agent':
            response = {'error': message}
        else:
            name = args[3].partition('@')[0] if len(args) > 3 else ''
            prefix = (('本机' if name == 'local' else name) + ' · ') if re.fullmatch(NAME, name) else ''
            response = panel('⚠️ ' + prefix + message, [])
    print(json.dumps(response, ensure_ascii=False))


if __name__ == '__main__':
    main(*sys.argv[1:])
