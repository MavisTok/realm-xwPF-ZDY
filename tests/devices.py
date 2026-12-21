"""Offline controller / agent / xwPF regressions. No SSH, systemd or real config."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'notifications'))
import device as d
from device import realm, Refused


class Devices(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / 'config.json'
        self.config.write_text('{"endpoints":[],"network":{"use_udp":true}}')
        self.rule = self.root / 'rules/rule-1.conf'
        self.state = dict(state='inactive', boot='enabled', standard=True)
        for item in (patch.object(d, 'DOG', self.root), patch.object(realm, 'ROOT', self.root),
                     patch.object(d, 'machine', return_value='a'*64),
                     patch.object(realm, 'status', return_value=self.state),
                     patch.object(realm, 'listening', return_value='')):
            item.start()
            self.addCleanup(item.stop)
        self.values = ['8443', 'example.org', '443', 'tcp']

    def apply(self, action, values):
        rev = realm.handle(action, values, 'preview')['revision']
        return realm.handle(action, values, rev)['done']

    def test_rule_lifecycle(self):
        self.apply('create', self.values)
        endpoint = d.read(self.config)['endpoints'][0]
        self.assertEqual(endpoint['network'], dict(no_tcp=False, use_udp=False))
        self.assertEqual(endpoint['remote'], 'example.org:443')
        with self.assertRaises(Refused):
            self.apply('create', self.values)
        self.apply('disable', ['1'])
        self.assertEqual(d.read(self.config)['endpoints'], [])
        self.assertIn('ENABLED="false"', self.rule.read_text())
        self.apply('enable', ['1'])
        self.assertEqual(d.read(self.config)['endpoints'], [endpoint])
        self.state['state'] = 'active'
        with patch.object(realm, 'service') as svc:
            self.apply('remove', ['1'])
            svc.assert_called_once_with('stop')
        self.assertFalse(self.rule.exists())

    def test_edit_preserves_metadata_and_activation(self):
        self.apply('create', self.values)
        self.rule.write_bytes(self.rule.read_bytes().replace(b'RULE_NOTE=""', b'RULE_NOTE="keep"'))
        self.apply('edit', ['1','9443','new.example.org','80'])
        self.assertIn('RULE_NOTE="keep"', self.rule.read_text())
        ep = d.read(self.config)['endpoints'][0]
        self.assertEqual(ep['listen'], '0.0.0.0:9443')
        self.assertEqual(ep['remote'], 'new.example.org:80')
        self.assertFalse(ep['network']['use_udp'])
        self.apply('create', self.values)
        with self.assertRaisesRegex(Refused, '已配置'):
            self.apply('edit', ['1', *self.values])
        self.apply('disable', ['1'])
        before = d.read(self.config)
        self.apply('edit', ['1','9443','example.org','8080','udp'])
        self.assertEqual(d.read(self.config), before)
        self.assertIn('ENABLED="false"', self.rule.read_text())
        self.apply('enable', ['1'])
        self.assertTrue(d.read(self.config)['endpoints'][-1]['network']['no_tcp'])

    def test_edit_rollback_and_invalid_input(self):
        self.apply('create', self.values)
        before = self.config.read_bytes(), self.rule.read_bytes()
        for host in ('example.org"','a$VAR','host;id'):
            with self.assertRaises(Refused):
                self.apply('edit', ['1','8443',host,'80'])
        self.state['state'] = 'active'
        with patch.object(realm, 'service') as svc:
            with self.assertRaisesRegex(Refused, '已恢复'):
                self.apply('edit', ['1','8443','new.example.org','80'])
            self.assertEqual(svc.call_count, 2)
        self.assertEqual(before, (self.config.read_bytes(), self.rule.read_bytes()))

    def test_command_allowlist(self):
        with patch.object(d, 'call') as call:
            for bad in (['commit','stop'], ['local','start','other'], ['local','upgrade'], ['edit','1','22']):
                with self.assertRaises(Refused):
                    d.realm_command(bad)
            call.assert_not_called()
            call.return_value = dict(revision='d'*64, summary='预览')
            for verb, op in [('pause','disable'),('resume','enable'),('delete','remove')]:
                d.realm_command([verb, '1'])
                call.assert_called_with(None, op, ['1'], 'preview')
            for action in ('start', 'stop', 'restart', 'install'):
                d.realm_command(['local', action])
                call.assert_called_with(None, 'install-realm' if action == 'install' else action, [], 'preview')

    def test_rollback(self):
        self.apply('create', self.values)
        before = self.config.read_bytes(), self.rule.read_bytes()
        self.state['state'] = 'active'
        with patch.object(realm, 'service', side_effect=[OSError(), 'done']) as svc:
            with self.assertRaisesRegex(Refused, '已恢复'):
                self.apply('disable', ['1'])
            self.assertEqual(svc.call_count, 2)
        self.assertEqual(before, (self.config.read_bytes(), self.rule.read_bytes()))

    def test_stale_and_complex(self):
        self.apply('create', self.values)
        rev = realm.handle('disable', ['1'], 'preview')['revision']
        self.config.write_text(self.config.read_text() + '\n')
        with self.assertRaises(Refused):
            realm.handle('disable', ['1'], rev)
        cfg = d.read(self.config)
        cfg['endpoints'][0]['remote_transport'] = 'secret'
        self.config.write_text(json.dumps(cfg))
        result = d.render('realm')
        self.assertNotIn('secret', str(result))
        self.assertNotIn('preview disable', str(result))
        with self.assertRaises(Refused):
            self.apply('remove', ['1'])
        self.assertEqual(d.read(self.config), cfg)

    def test_native_config_readonly(self):
        content = '{"endpoints":[{"listen":"0.0.0.0:8080","remote":"example.org:80"}]}'
        self.config.write_text(content)
        self.assertTrue(realm.handle('realm', [], 'preview')['readonly'])
        with self.assertRaises(Refused):
            self.apply('create', self.values)
        self.assertEqual(self.config.read_text(), content)

    def test_invalid_target_or_action(self):
        for bad in ['a$HOME', '$(id)', 'bad\nname', '-rf', '1.2.3.999', 'a";echo']:
            with self.assertRaises(Refused):
                self.apply('create', ['8080', bad, '80', 'tcp'])
        with self.assertRaises(Refused):
            d.agent(['start', [], 'preview', 'wrong-id'])
        with self.assertRaises(Refused):
            d.agent(['shell', ['whoami'], 'preview', d.machine()])
        with self.assertRaises(Refused):
            d.call({'host': '-oBadOption', 'port': ''}, 'info')
        self.assertFalse(self.rule.exists())

    def test_registry_rebinding(self):
        result = dict(result=dict(machine='b'*64, host='sg', realm='missing', ports=1, gib=0))
        with patch.object(d.subprocess, 'run', return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(result).encode())) as run:
            d.manage('add', 'hk', 'example.org', '2202')
            old = d.registry()['hk']['binding']
            d.render('info', 'hk')
            argv = run.call_args.args[0]
            self.assertIn('-oStrictHostKeyChecking=yes', argv)
            self.assertIn('-oBatchMode=yes', argv)
            self.assertEqual(argv[-1], '/usr/local/bin/dog --device-agent')
            self.assertEqual(json.loads(run.call_args.kwargs['input'])[-1], 'b'*64)
            d.manage('remove', 'hk')
            d.manage('add', 'hk', 'example.net')
            with self.assertRaises(Refused):
                d.render('detach', 'hk@'+old)
            with self.assertRaises(Refused):
                d.render('commit', 'hk@'+old, 'c'*64, 'stop')
            self.assertEqual(d.registry()['hk']['host'], 'example.net')
            self.assertEqual((self.root / 'devices.json').stat().st_mode & 0o777, 0o600)

    def test_paginate_and_node_preview(self):
        with patch.object(d, 'call', return_value={'revision': 'd'*64, 'summary': '节点'}) as call:
            page = d.render('preview', 'local', 'add', 'reality', '10001')
            call.assert_called_once_with(None, 'add', ['10001', 'reality'], 'preview')
            parts = page['rows'][0][1][1].split()
            call.return_value = {'done': '成功'}
            d.render(*parts[1:])
            call.assert_called_with(None, 'add', ['10001', 'reality'], 'd'*64)
        self.assertEqual(d.paginate(list(range(8)), 1, 'next')[0], [6, 7])


if __name__ == '__main__':
    unittest.main()
