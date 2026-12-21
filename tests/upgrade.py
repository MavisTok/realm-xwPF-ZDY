"""Offline maintenance checks. Never start systemd, change a host, or fetch software."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'notifications'))
import upgrade as u
import device


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        for obj, key, value in ((u, 'BASE', base), (u, 'BIN', base/'bin'), (u.realm, 'ROOT', base/'realm')):
            item = patch.object(obj, key, value)
            item.start()
            self.addCleanup(item.stop)
        for number in (1, 2):
            source = base/str(number)
            source.mkdir()
            (source/'port-traffic-dog.sh').write_text(f'readonly SCRIPT_VERSION="1.{number}.0"')
        (base/'current').symlink_to(base/'1')
        pin = base/'release.pin'
        pin.write_text('v1.2.0 ' + 'a'*64)
        pin.chmod(0o600)
        patcher = patch.object(u, 'PIN', pin)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = base/'maintenance.json'

    def test_status_preview_confirm_and_replay(self):
        with patch.object(u.subprocess, 'run') as run:
            preview = u.handle('upgrade', 'preview')
            self.assertIn('1.1.0', preview['summary'])
            with self.assertRaises(u.Refused):
                u.handle('upgrade', 'c'*64)
            run.assert_not_called()
            u.handle('upgrade', preview['revision'])
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[0], 'systemd-run')
            token = json.loads(self.state.read_bytes())['id']
            self.assertEqual(cmd[-1], token)
            run.return_value.stdout = 'active'
            self.assertTrue(u.handle('version', 'preview')['running'])
            with self.assertRaises(u.Refused):
                u.handle('upgrade', preview['revision'])
            with self.assertRaises(u.Refused):
                u.worker('wrong')
            def switched(argv, **kwargs):
                if argv[-1] == '--dog-only':
                    (u.BASE/'current').unlink()
                    (u.BASE/'current').symlink_to(u.BASE/'2')
            run.side_effect = switched
            u.worker(token)
            self.assertIn('v1.2.0', u.handle('version', 'preview')['text'])
            self.assertIn('已完成', u.handle('version', 'preview')['text'])
            with self.assertRaises(u.Refused):
                u.handle('upgrade', preview['revision'])

    def test_changed_target_stops_confirmation_and_worker(self):
        first = u.handle('upgrade', 'preview')['revision']
        u.PIN.write_text('v1.3.0 ' + 'b'*64 + '\n')
        with patch.object(u.subprocess, 'run') as run:
            with self.assertRaises(u.Refused):
                u.handle('upgrade', first)
            run.assert_not_called()
            u.handle('upgrade', u.handle('upgrade', 'preview')['revision'])
            token = json.loads(self.state.read_bytes())['id']
            run.reset_mock()
            u.PIN.write_text('v1.3.0 ' + 'c'*64 + '\n')
            with self.assertRaises(u.Refused):
                u.worker(token)
            run.assert_not_called()
            self.assertEqual(json.loads(self.state.read_bytes())['state'], 'failed')

    def test_pin_required_and_private(self):
        for data, mode in [('main ' + 'd'*64, 0o600), ('v1.3.0 ' + 'd'*64, 0o644)]:
            u.PIN.write_text(data)
            u.PIN.chmod(mode)
            with self.assertRaises(u.Refused):
                u.handle('upgrade', 'preview')
        u.PIN.unlink()
        with self.assertRaises(u.Refused):
            u.handle('upgrade', 'preview')

    def test_failures(self):
        rev = u.handle('upgrade', 'preview')['revision']
        with patch.object(u.subprocess, 'run', side_effect=OSError()):
            with self.assertRaises(u.Refused):
                u.handle('upgrade', rev)
        self.assertIn('失败', u.handle('version', 'preview')['text'])
        with patch.object(u.subprocess, 'run') as run:
            u.handle('upgrade', u.handle('upgrade', 'preview')['revision'])
            run.return_value.stdout = 'inactive'
            self.assertIn('中断', u.handle('version', 'preview')['text'])
            run.side_effect = subprocess.CalledProcessError(1, ['dog'])
            with self.assertRaises(subprocess.CalledProcessError):
                u.worker(json.loads(self.state.read_bytes())['id'])
            self.assertIn('失败', u.handle('version', 'preview')['text'])

    def test_reject_custom_arguments_and_existing_realm(self):
        with patch.object(device, 'machine', return_value='target'), patch.object(u, 'handle') as handle:
            with self.assertRaises(u.Refused):
                device.agent(['upgrade',['evil.example'],'preview','target'])
            with self.assertRaises(u.Refused):
                device.agent(['upgrade',[],'preview','target'], 'key', True)
            handle.assert_not_called()
        with patch.object(u.realm,'status',return_value={'state':'missing'}):
            u.realm.ROOT.mkdir()
            (u.realm.ROOT/'config.json').write_text('{}')
            with self.assertRaises(u.Refused):
                u.handle('install-realm','preview')


if __name__ == '__main__':
    unittest.main()
