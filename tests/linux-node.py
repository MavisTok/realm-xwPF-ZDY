#!/usr/bin/env python3
"""Linux 节点管理与迁移集成测试。必须用 unshare -n 运行；不使用系统服务、宿主机规则或用户配置。"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'notifications'))
import singbox_node as node


def main():
    if os.geteuid() or os.path.samefile('/proc/self/ns/net', '/proc/1/ns/net') or socket.if_nameindex() != [(1, 'lo')]:
        sys.exit('仅限 root 在空白独立网络空间中运行: unshare -n python3 -B tests/linux-node.py')
    real = node.run
    binary = Path('/etc/sing-box/bin/sing-box')
    assert binary.is_file()
    real('ip', 'link', 'set', 'lo', 'up')
    # 提供仅存在于当前命名空间的默认路由，供 sing-box 探测网卡；不接入公网。
    real('ip', 'link', 'add', 'dummy0', 'type', 'dummy')
    real('ip', 'addr', 'add', '192.0.2.10/24', 'dev', 'dummy0')
    real('ip', 'link', 'set', 'dummy0', 'up')
    real('ip', 'route', 'add', 'default', 'via', '192.0.2.1', 'dev', 'dummy0')
    with tempfile.TemporaryDirectory() as temp:
        node.DOG = Path(temp) / 'dog'
        node.SB = Path(temp) / 'sb'
        node.DOG.mkdir()
        (node.SB / 'conf').mkdir(parents=True)
        (node.SB / 'bin').mkdir()
        (node.SB / 'bin/sing-box').symlink_to(binary)
        (node.SB / 'sh').mkdir()
        generator = node.SB / 'sh/sing-box.sh'
        generator.write_text('''[[ $1 == gen && $2 == socks ]] || exit 1
echo "使用协议: Socks"
echo '{"inbounds":[{"type":"socks","tag":"Socks-'"$3"'.json","listen":"::","listen_port":'"$3"', "users":[{"username":"demo","password":"test"}]}]}'
''')
        (node.SB / 'config.json').write_text('{"log":{"level":"error"},"outbounds":[{"type":"direct","tag":"direct"}]}')
        inbound = {'type': 'socks', 'tag': 'Socks-18001.json', 'listen': '127.0.0.1', 'listen_port': 18001}
        (node.SB / 'conf' / inbound['tag']).write_bytes(node.encode({'inbounds': [inbound]}))
        conf = node.DOG / 'config.json'
        ctl = {'enabled': True, 'since': 55, 'admin_id': '123', 'viewers': {'456': {'ports': ['18001'], 'editable': ['18001']}}}
        dog = {'notifications': {'telegram': {'control': ctl}}, 'nftables': {'family': 'inet', 'table_name': 'port_traffic_monitor'}, 'ports': {}}
        conf.write_bytes(node.encode(dog))
        # 仅加载生产脚本函数，替换配置目录，不运行安装入口。
        script = node.SCRIPT.read_text().rsplit('\nmain "$@"', 1)[0].replace('readonly CONFIG_DIR="/etc/port-traffic-dog"', 'readonly CONFIG_DIR="' + str(node.DOG) + '"')
        real('bash', '-s', data=script + '''
init_nftables
create_port_config 18001 double 100GB demo
add_nftables_rules 18001
apply_nftables_quota 18001 100GB
''')
        cron = '5 0 1 * * /dog --reset-port 18001 >/dev/null 2>&1  # 端口流量狗自动重置端口18001\n'
        child = None
        fail_next = False

        def stop():
            nonlocal child
            if child and child.poll() is None:
                child.terminate()
                child.wait(5)
            child = None

        def sandbox(*args, data=None):
            nonlocal child, cron, fail_next
            if args[0] == 'crontab':
                if args[1] == '-l':
                    return cron
                assert args[1] == '-'
                cron = data
                return ''
            if args[0] == 'systemctl':
                assert args[-1] == 'sing-box'
                if args[1] == 'is-active':
                    assert child and child.poll() is None
                else:
                    stop()
                    if args[1] == 'restart':
                        if fail_next:
                            fail_next = False
                            raise RuntimeError('模拟启动失败')
                        child = subprocess.Popen([binary, 'run', '-c', node.SB / 'config.json', '-C', node.SB / 'conf'], cwd=temp)
                return ''
            if args[0] == '/bin/bash':
                assert args[1:4] == (str(generator), 'gen', 'socks')
                return real(*args, data=data)
            assert args[0] in ('ss', 'nft', 'ip', str(node.SB / 'bin/sing-box')), args[0]
            return real(*args, data=data)

        def traffic(addr, port):
            with socket.create_connection((addr, port), timeout=2) as s:
                s.sendall(b'\x05\x01\x00')
                assert s.recv(2) == b'\x05\x00'
            time.sleep(0.15)

        def snapshot(port):
            _, values = node.nft_plan(json.loads(conf.read_text()), str(port), '18009')
            quota = json.loads(real('nft', '-j', 'list', 'quota', 'inet', 'port_traffic_monitor', 'port_18001_quota'))
            used = next(q['quota']['used'] for q in quota['nftables'] if 'quota' in q)
            return values['input'], values['output'], used

        def move(actor, old, new, address):
            config = json.loads(conf.read_text())
            rev = node.prepare(config, actor, 55, old, new, address)[0]
            node.main(actor, '55', old, new, address, rev)

        def manage(op, port='18002', proto='-'):
            args = ('123', 55, op, port, proto)
            return node.execute(*args, node.execute(*args, 'preview'))

        node.run = sandbox
        try:
            node.restart('18001')
            traffic('127.0.0.1', 18001)
            before = snapshot(18001)
            print('before (in, out, quota used):', before)
            assert min(before) > 0
            move('456', '18001', '18002', '-')
            after = snapshot(18002)
            print('after:', after)
            assert before == after and not node.listening(18001)
            assert '--reset-port 18002 ' in cron
            assert json.loads(conf.read_text())['notifications']['telegram']['control']['viewers']['456']['editable'] == ['18002']
            backup = json.loads((node.DOG / 'traffic_data.json').read_text())['18002']
            assert (backup['input'], backup['output']) == before[:2]
            traffic('127.0.0.1', 18002)
            more = snapshot(18002)
            print('after more traffic:', more)
            assert all(x > y for x, y in zip(more, after))
            move('123', '18002', '18002', '192.0.2.10')
            assert snapshot(18002) == more
            traffic('192.0.2.10', 18002)
            stable = snapshot(18002)
            fail_next = True
            try:
                move('123', '18002', '18003', '-')
            except node.Refused as exc:
                assert '已还原' in str(exc), str(exc)
                print('failure injection:', exc)
            else:
                raise AssertionError('expected rollback')
            assert snapshot(18002) == stable and not node.listening(18003)
            traffic('192.0.2.10', 18002)
            print('PASS: real sing-box, TCP, nft counters, quota, IP, ACL, backup, rollback')
            stable = snapshot(18002)
            manage('pause')
            assert not node.listening(18002) and snapshot(18002) == stable
            node.restart_absent(18002)
            manage('resume')
            assert snapshot(18002) == stable
            traffic('192.0.2.10', 18002)
            fail_next = True
            try:
                manage('add', '18004', 'socks')
            except node.Refused as exc:
                assert '重启与监听检查失败，已还原' in str(exc), str(exc)
            else:
                raise AssertionError('expected rollback')
            assert '18004' not in json.loads(conf.read_bytes())['ports']
            assert '18004' not in real('nft', 'list', 'table', 'inet', 'port_traffic_monitor')
            assert not node.listening(18004)
            manage('add', '18004', 'socks')
            assert node.listening(18004)
            nodes = json.loads(node.execute('123', 55, 'list', '-', '-', '-'))
            assert [n['port'] for n in nodes if n['listening']] == ['18002', '18004']
            assert 'password' not in str(nodes)
            assert '18004' in (node.DOG / 'monitor.nft').read_text()
            assert '18004' in json.loads((node.DOG / 'traffic_data.json').read_bytes())
            manage('delete', '18004')
            assert not node.listening(18004) and node.listening(18002)
            manage('delete')
            assert not node.listening(18002)
            cfg = json.loads(conf.read_bytes())
            assert not cfg['notifications']['telegram']['control']['viewers']
            assert '18002' in cfg['ports'] and '18004' in cfg['ports']
            print('PASS: pause, cold restart, resume, add rollback, add, snapshot, delete')
        finally:
            stop()
            node.run = real


if __name__ == '__main__':
    main()
