"""Root-only dog device registry, fixed SSH agent protocol and admin panels."""
import fcntl
import hashlib
import ipaddress
import json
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

DOG = node.DOG
NAME = r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,23}'
HOST = r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,252}'
DIGEST = r'[0-9a-f]{64}'
USAGE = 'dog device list | add <名称> <SSH 主机或别名> [端口] | check <名称> | remove <名称>'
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


def agent(request):
    action, args, expected, target = request
    require(isinstance(action, str) and isinstance(args, list) and len(args) <= 4 and
            all(isinstance(x, str) and re.fullmatch(r'[A-Za-z0-9.:-]{1,253}', x) for x in args)
            and (expected == 'preview' or re.fullmatch(DIGEST, expected)), '请求格式无效。')
    require(target == machine() or (target == '' and action == 'info'), '设备身份已变化，请重新登记。')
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
        require('%' not in host, '请使用 SSH 别名。')
    else:
        require(re.fullmatch(HOST, host), 'SSH 主机无效。')
    ssh = ['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=5',
           '-oClearAllForwardings=yes', '-oForwardAgent=no', '-oForwardX11=no', '-oControlPath=none',
           '-oUpdateHostKeys=no', '-l', 'root']
    if port:
        ssh.extend(['-p', str(node.port_number(port))])
    ssh.extend(['--', host, '/usr/local/bin/dog --device-agent'])
    try:
        proc = subprocess.run(ssh, input=json.dumps(request).encode() + b'\n', capture_output=True,
                              timeout=35 if expected != 'preview' else 12, check=True)
        response = json.loads(proc.stdout)
        if 'error' in response:
            raise Refused(clean(response['error']))
        return response['result']
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        raise Refused('设备连接失败，请检查 SSH 主机密钥、授权和 dog 版本。若已确认操作，请先刷新核对结果。') from error


def forget(name, binding=None):
    with (DOG / '.devices.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        devices = registry()
        require(name in devices and (binding is None or binding == devices[name]['binding']),
                '登记信息已变化，请重新选择。')
        del devices[name]
        node.write(DOG / 'devices.json', node.encode(devices))


def manage(cmd='list', name='', host='', port=''):
    if cmd == 'list':
        print('local · 本机')
        for alias, item in registry().items():
            print(alias, item['host'], item['port'] or 'SSH 默认端口')
        return
    require(re.fullmatch(NAME, name) and name != 'local', USAGE)
    if cmd == 'remove' and not host and not port:
        forget(name)
        print('已移除', name)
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
        require(name not in devices, '名称已存在，请先移除旧设备。')
        item = dict(host=host, port=port, binding=secrets.token_hex(8))
        info = call(item, 'info')
        require(re.fullmatch(DIGEST, info['machine']), '设备验证失败。')
        devices[name] = dict(item, machine=info['machine'])
        node.write(DOG / 'devices.json', node.encode(devices))
        print('已登记', name)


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


def render(command, ref='local', *args):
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
        rows.extend([nav, [['➕ 接入设备', 'fleet guide'], ['🏠 本机主页', 'home']]])
        return dict(text=f'🖥 设备管理 · 共 {len(names)} 台\n点击设备查看状态，或直接管理 Realm。', rows=rows,
                    pending='', target='')
    if command == 'guide':
        return panel('➕ 接入设备\n1. 两端安装或更新 dog，只有主控启用此机器人。\n'
                     '2. 在主控配置 root SSH 密钥并核验目标主机指纹。\n'
                     '3. 在主控执行 dog device add hk 目标主机 22，再刷新设备列表。\n'
                     '请勿通过聊天发送密码、私钥或 Token。', [])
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
            return panel(title + '确认从主控移除设备？远端配置和 SSH 授权仍保留。',
                         [[['取消', 'fleet list'], ['确认移除', route('detach')]]])
        forget(name, binding)
        return panel(title + '已移除。如需撤销访问，请同步移除远端 SSH 公钥授权。', [])
    states = {'missing': '未安装或不可用', 'active': '运行中', 'inactive': '已停止', 'failed': '启动失败',
              'retrying': '自动重试中'}
    if command == 'info':
        info = call(device, command)
        return panel(title + clean(info['host']) + f"\n整机本期收发 {float(info['gib']):g} GiB · 监控 {int(info['ports'])} 项"
                     + '\nRealm ' + states.get(info['realm'], '状态未知'),
                     [[['📊 端口流量', route('traffic')], ['🌐 节点管理', route('nodes')]],
                      [['🔀 Realm 管理', route('realm')], ['🔄 刷新', route('info')]]])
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
        require(is_node or action in realm.SERVICES or action in realm.RULES, '无效操作。')
        require(all(re.fullmatch(r'[A-Za-z0-9.:-]{1,253}', x) for x in values), '参数包含不支持的字符。')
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
            return panel(text + '\n请在目标机安装本仓库的 xwPF 并检查 realm.service。', [back])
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
            line = sys.stdin.buffer.readline(2049)
            require(len(line) <= 2048, '请求过长。')
            response = {'result': agent(json.loads(line))}
        elif mode == 'panel':
            actor, since, *command = args
            ctl = read(DOG / 'config.json')['notifications']['telegram']['control']
            require(ctl['enabled'] and ctl['admin_id'] == actor and ctl['since'] == int(since), '需要管理员权限。')
            response = render(*command)
        else:
            sys.exit(1)
    except (Refused, OSError, ValueError, KeyError, IndexError, AttributeError, TypeError, subprocess.SubprocessError) as error:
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
