#!/usr/bin/env python3
"""本地模拟 233boy、systemd、nft、tc、ss 与 cron；不需要 root 或网络。"""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('node', Path(__file__).resolve().parents[1] / 'notifications/singbox_node.py')
node = importlib.util.module_from_spec(spec)
spec.loader.exec_module(node)


class NodeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        node.SB = Path(tmp.name) / 'sing-box'
        node.DOG = Path(tmp.name) / 'dog'
        node.DOG.mkdir()
        (node.SB / 'conf').mkdir(parents=True)
        (node.SB / 'config.json').write_text('{"outbounds":[]}')
        (node.SB / 'sh').mkdir()
        (node.SB / 'sh/sing-box.sh').touch()
        self.path = node.SB / 'conf/VLESS-REALITY-10001.json'
        self.dest = node.SB / 'conf/VLESS-REALITY-20001.json'
        self.obj = {'inbounds': [{'listen_port': 10001, 'listen': '::', 'tag': self.path.name,
                                  'type': 'vless', 'users': [{'uuid': 'private'}]}], 'outbounds': [{'tag': 'public_key_test'}]}
        self.path.write_bytes(node.encode(self.obj))
        self.config = {'ports': {'10001': {'name': '端口 10001', 'counter_key': '10001', 'rule_id': 10001,
                         'remark': '客户', 'billing_mode': 'double', 'quota': {'monthly_limit': '100GB', 'reset_day': 8},
                         'expiry': {'expire_date': '2020-01-01'}, 'bandwidth_limit': {'enabled': True, 'rate': '20Mbps'}},
                         '30000-30010,44444': {}}, 'nftables': {'family': 'inet', 'table_name': 'dog'},
                       'notifications': {'telegram': {'control': {'enabled': True, 'admin_id': '123', 'since': 55,
                        'viewers': {'456': {'ports': ['10001'], 'editable': ['10001']},
                                    '777': {'ports': ['10001'], 'panel': {'mid': '1'}}}}}}}
        self.cfg = node.DOG / 'config.json'
        self.cfg.write_bytes(node.encode(self.config))
        self.history = node.DOG / 'reset_history.log'
        self.history.write_text('1|10001|158\n2|100010|42\n')
        self.usage = node.DOG / 'traffic_data.json'
        self.usage.write_text('{"10001":{"input":1},"443":{"input":4}}')
        self.cron = '5 0 8 * * /dog --reset-port 10001 >/dev/null 2>&1  # 端口流量狗自动重置端口10001\n# keep 10001\n'
        self.initial_cron = self.cron
        self.active = self.monitored = 10001
        self.fail = None
        self.busy = False
        self.calls = []
        mock = patch.object(node, 'run', self.run_fake)
        mock.start()
        self.addCleanup(mock.stop)
        clock = patch.object(node.time, 'sleep', lambda _: None)
        clock.start()
        self.addCleanup(clock.stop)

    def dump(self):
        lines = ['table inet dog {', 'counter port_10001_in { # handle 1', 'packets 2 bytes 9007199254740993', '}',
                 'counter port_10001_out { # handle 2', 'packets 3 bytes 700', '}']
        for chain in ['input', 'output', 'forward']:
            lines.append('chain ' + chain + ' { # handle 3')
            for direction, selector in [('in', 'dport'), ('out', 'sport')]:
                if (chain == 'output' and direction == 'in') or (chain == 'input' and direction == 'out'):
                    continue
                for proto in ['tcp', 'udp']:
                    for rule in ['drop comment "expiry_block_10001"', 'quota name "port_10001_quota" drop',
                                 f'counter name "port_10001_{direction}"']:
                        lines.append(f'{proto} {selector} {self.monitored} {rule} # handle {len(lines)}')
            lines.append('tcp dport 443 counter name "port_443_in" # handle 234')
            lines.append('}')
        return '\n'.join(lines + ['}'])

    def run_fake(self, *args, data=None):
        self.calls.append(args)
        if 'gen' in args:
            return '使用协议: VLESS-REALITY\n' + json.dumps(self.obj)
        if args == ('ss', '-H', '-lntup'):
            return f'tcp LISTEN 0 10 *:{self.active} *:* users:(("sing-box",pid=23))'
        if args[0] == 'ss':
            if self.busy or int(args[-1][1:]) == self.active:
                return 'users:(("sing-box",pid=23,fd=3))'
            return ''
        if args[0] == 'ip':
            return '[{"addr_info":[{"local":"192.0.2.1"}]}]'
        if args[1] == 'check':
            staged = list(Path(args[-1]).glob('*.json'))
            if (Path(args[-1]) / self.dest.name).exists():
                self.assertTrue(self.path.is_file())
                self.assertEqual(len(staged), 1)
            else:
                self.assertLessEqual(len(staged), 1)
            if self.fail == 'check':
                raise ValueError('invalid config')
        elif args[0] == 'systemctl':
            if args[1] == 'stop':
                self.active = None
            if args[1] == 'restart':
                if self.fail == 'restart' and self.dest.exists():
                    raise ValueError('restart failed')
                self.active = 20001 if self.dest.exists() else (10001 if self.path.exists() else None)
                if self.fail == 'inactive' and not self.active:
                    raise ValueError('injected failure')
        elif args[0] == 'nft':
            if 'list' in args:
                return self.dump()
            if '-c' not in args:
                self.assertEqual(len(data.splitlines()), 24)
                self.assertNotIn('443', data)
                self.assertNotIn('delete', data)
                self.monitored = int(re.search(r'[ds]port (\d+)', data)[1])
        elif args[0] == 'crontab':
            if args[1] == '-l':
                return self.cron
            self.cron = data
        elif '--node-tc' in args:
            self.assertIn(args[-1], json.loads(self.cfg.read_text())['ports'])
            if self.fail == 'tc' and args[-2:] == ('apply', '20001'):
                raise ValueError('tc failed')
        else:
            raise AssertionError(args)
        return ''

    def invoke(self, uid='456', new='20001', addr='-', expected='preview', old='10001'):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            node.main(uid, '55', old, new, addr, expected)
        return buf.getvalue().strip()

    def manage(self, op, port='10001', proto='-', actor='123', rev='preview'):
        return node.execute(actor, 55, op, port, proto, rev)

    def test_lifecycle_permissions_and_snapshot(self):
        for actor in ('456', '777', '555'):
            for op in ('pause', 'resume', 'add', 'delete', 'list'):
                with self.subTest(op=op, actor=actor), self.assertRaises(node.Refused):
                    self.manage(op, actor=actor)
        self.assertEqual(self.calls, [])
        for port, proto in [('10001', 'ss'), ('30001', 'ss'), ('23456', '../bad'), ('0', 'ss')]:
            with self.assertRaises(node.Refused):
                self.manage('add', port, proto)
        revision = self.manage('delete')
        self.path.write_bytes(self.path.read_bytes().replace(b'private', b'changed'))
        with self.assertRaisesRegex(node.Refused, '已变化'):
            self.manage('delete', rev=revision)
        self.assertFalse(any(c[1] == 'restart' for c in self.calls))
        self.assertNotIn('changed', self.manage('list'))

    def test_pause_resume_and_reservations(self):
        before = self.path.read_bytes()
        self.manage('pause', rev=self.manage('pause'))
        paused = node.paused_dir() / self.path.name
        self.assertEqual(paused.read_bytes(), before)
        self.assertFalse(self.path.exists())
        self.assertTrue(json.loads(self.manage('list'))[0]['paused'])
        with self.assertRaises(node.Refused):
            self.invoke()
        with self.assertRaises(node.Refused):
            self.manage('add', '10001', 'ss')
        with self.assertRaises(node.Refused):
            self.manage('pause')
        self.busy = True
        with self.assertRaises(node.Refused):
            self.manage('resume')
        self.busy = False
        self.manage('resume', rev=self.manage('resume'))
        self.assertFalse(paused.exists())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(json.loads(self.cfg.read_bytes()), self.config)

    def test_local_without_telegram_and_paused_delete(self):
        del self.config['notifications']
        self.cfg.write_bytes(node.encode(self.config))
        self.manage('pause', actor=None, rev=self.manage('pause', actor=None))
        self.calls.clear()
        self.manage('delete', actor=None, rev=self.manage('delete', actor=None))
        self.assertFalse(list(node.paused_dir().iterdir()))
        self.assertFalse(self.calls)
        self.assertEqual(json.loads(self.cfg.read_bytes()), self.config)

    def test_delete_rollback_and_monitor_reuse(self):
        self.fail = 'inactive'
        with self.assertRaisesRegex(node.Refused, '已还原'):
            self.manage('delete', rev=self.manage('delete'))
        self.assertEqual(json.loads(self.cfg.read_bytes()), self.config)
        self.assertEqual(self.active, 10001)
        self.fail = None
        self.manage('delete', rev=self.manage('delete'))
        self.assertFalse(self.path.exists())
        self.assertFalse(json.loads(self.cfg.read_bytes())['notifications']['telegram']['control']['viewers'])
        args = ('add', '10001', 'reality')
        rev = self.manage(*args)
        self.assertFalse(any('gen' in c for c in self.calls))
        message = self.manage(*args, rev=rev)
        self.assertNotIn('private', message)
        self.assertEqual(json.loads(self.cfg.read_bytes())['ports'], self.config['ports'])
        self.assertEqual(self.active, 10001)
        self.assertFalse(any(c[0] == 'nft' and '-f' in c for c in self.calls))

    def test_migrate(self):
        token = self.invoke()
        self.assertTrue(self.path.exists())
        self.invoke(expected=token)
        self.assertEqual((self.monitored, self.active), (20001, 20001))
        obj = json.loads(self.dest.read_text())
        self.assertEqual(obj['inbounds'][0]['users'], self.obj['inbounds'][0]['users'])
        self.assertEqual(obj['inbounds'][0]['listen_port'], 20001)
        self.assertEqual(obj['inbounds'][0]['tag'], self.dest.name)
        self.assertEqual(obj['outbounds'], self.obj['outbounds'])
        self.assertFalse(self.path.exists())
        cfg = json.loads(self.cfg.read_text())
        self.assertNotIn('10001', cfg['ports'])
        self.assertEqual(cfg['ports']['20001']['counter_key'], '10001')
        self.assertEqual(cfg['ports']['20001']['rule_id'], 20001)
        viewers = cfg['notifications']['telegram']['control']['viewers']
        self.assertEqual(viewers['456'], {'ports': ['20001'], 'editable': ['20001']})
        self.assertEqual(viewers['777'], {'ports': ['20001']})
        usage = json.loads(self.usage.read_text())
        self.assertEqual(usage['20001']['input'], 9007199254740993)
        self.assertEqual(usage['20001']['output'], 700)
        self.assertNotIn('10001', usage)
        self.assertEqual(usage['443']['input'], 4)
        self.assertEqual(self.history.read_text(), '1|20001|158\n2|100010|42\n')
        self.assertIn('--reset-port 20001 ', self.cron)
        self.assertIn('# keep 10001', self.cron)
        with self.assertRaises(node.Refused):
            self.invoke(old='20001', new='20002')

    def test_admin_address(self):
        args = ('123', '10001', '192.0.2.1')
        self.invoke(*args, expected=self.invoke(*args))
        self.assertEqual(json.loads(self.path.read_text())['inbounds'][0]['listen'], '192.0.2.1')
        self.assertFalse(any(call[0] == 'nft' for call in self.calls))

    def test_rejections(self):
        for args in [('777',), ('888',), ('456', '443'), ('456', '20001', '::'), ('456', '30005'),
                     ('123', '44444'), ('123', '20001', '192.0.2.2'), ('123', '0'), ('456', '20001', '-', 'fake')]:
            with self.subTest(args=args), self.assertRaises(node.Refused):
                self.invoke(*args)
        self.busy = True
        with self.assertRaises(node.Refused):
            self.invoke()
        self.busy = False
        token = self.invoke()
        self.config['notifications']['telegram']['control']['viewers']['456']['editable'] = []
        self.cfg.write_bytes(node.encode(self.config))
        with self.assertRaises(node.Refused):
            self.invoke(expected=token)
        self.assertTrue(self.path.exists())
        self.assertFalse(self.dest.exists())

    def test_missing_rules_and_ambiguous_configuration(self):
        # 缺少出站规则、多个入站共用同一端口时，不停止服务。
        with patch.object(self, 'dump', lambda: 'table inet dog {}'):
            with self.assertRaises(node.Refused):
                self.invoke(expected=self.invoke())
        self.assertNotIn(('systemctl', 'stop', 'sing-box'), self.calls)
        (self.path.parent / 'conflict.json').write_bytes(self.path.read_bytes())
        with self.assertRaises(node.Refused):
            self.invoke()

    def test_rollback(self):
        for stage in ('check', 'tc', 'restart'):
            self.fail = stage
            before = copy.deepcopy(self.config)
            with self.subTest(stage=stage), self.assertRaisesRegex(node.Refused, '已还原'):
                self.invoke(expected=self.invoke())
            self.assertEqual(json.loads(self.cfg.read_text()), before)
            self.assertEqual(json.loads(self.path.read_text()), self.obj)
            self.assertFalse(self.dest.exists())
            self.assertEqual((self.monitored, self.active), (10001, 10001))
            self.assertEqual(self.cron, self.initial_cron)
            self.assertIn('1|10001|158', self.history.read_text())
            self.assertEqual(json.loads(self.usage.read_text())['10001'], {'input': 1})


if __name__ == '__main__':
    unittest.main()
