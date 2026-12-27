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
        self.asset = dict(name='port-traffic-dog.tar.gz', state='uploaded', digest='sha256:' + 'a'*64)
        self.release = dict(draft=False, prerelease=False, tag_name='v1.2.0', assets=[self.asset])
        patcher = patch.object(u, 'fetch_release', return_value=self.release)
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(u, 'PIN', base/'release.pin', create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = base/'maintenance.json'

    def test_status_preview_confirm_and_replay(self):
        with patch.object(u.subprocess, 'run') as run:
            preview = u.handle('upgrade', 'preview')
            self.assertIn('1.1.0', preview['summary'])
            self.assertIn('v1.2.0', preview['summary'])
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
            self.assertEqual(run.call_args_list[-2].args[0], [
                str(u.BIN/'dog'), 'update', '--release', 'v1.2.0', 'a'*64, '--dog-only'])
            self.assertIn('v1.2.0', u.handle('version', 'preview')['text'])
            self.assertIn('已完成', u.handle('version', 'preview')['text'])
            with self.assertRaises(u.Refused):
                u.handle('upgrade', preview['revision'])

    def test_changed_target_stops_confirmation_and_worker(self):
        first = u.handle('upgrade', 'preview')['revision']
        with patch.object(u.subprocess, 'run') as run:
            self.release['tag_name'] = 'v1.3.0'
            with self.assertRaises(u.Refused):
                u.handle('upgrade', first)
            self.release['tag_name'] = 'v1.2.0'
            self.asset['digest'] = 'sha256:' + 'b'*64
            with self.assertRaises(u.Refused):
                u.handle('upgrade', first)
            run.assert_not_called()
            u.handle('upgrade', u.handle('upgrade', 'preview')['revision'])
            token = json.loads(self.state.read_bytes())['id']
            run.reset_mock()
            self.asset['digest'] = 'sha256:' + 'c'*64
            with self.assertRaises(u.Refused):
                u.worker(token)
            run.assert_not_called()
            self.assertEqual(json.loads(self.state.read_bytes())['state'], 'failed')

    def test_latest_ignores_legacy_pin(self):
        self.release['assets'].insert(0, dict(name='checksums.txt'))
        self.release['tag_name'] = 'v1.10.0'
        with patch.object(u, 'version', return_value='1.9.9'):
            expected = 'v1.10.0 ' + 'a'*64
            self.assertEqual(u.target(), expected)
            u.PIN.write_text('v1.3.0 ' + 'd'*64)
            u.PIN.chmod(0o600)
            self.assertEqual(u.target(), expected)
            self.fetch.return_value = {}
            with self.assertRaises(u.Refused):
                u.target()

    def test_invalid_release(self):
        for field in self.release:
            with self.subTest(missing=field), self.assertRaises(u.Refused):
                self.fetch.return_value = self.release.copy()
                del self.fetch.return_value[field]
                u.target()
        for field, values in {
            'draft': [True, None, 0], 'prerelease': [True, None, 0],
            'tag_name': [None, 'main', '1.2.0', 'v1.2', 'v1.2.0-rc1', 'v1.2.0\n'],
            'assets': [None, {}, [], [None], [self.asset, self.asset.copy()],
                       [self.asset, dict(self.asset, state='new')]],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(u.Refused):
                    self.fetch.return_value = {**self.release, field: value}
                    u.target()

    def test_invalid_asset(self):
        for field in self.asset:
            with self.subTest(missing=field), self.assertRaises(u.Refused):
                asset = self.asset.copy()
                del asset[field]
                self.release['assets'] = [asset]
                u.target()
        for field, values in {
            'name': ['port-traffic-dog.tar.gz.sig'], 'state': ['new'],
            'digest': [None, 'a'*64, 'sha512:' + 'a'*64, 'sha256:' + 'A'*64,
                       'sha256:' + 'g'*64, 'sha256:' + 'a'*63, 'sha256:' + 'a'*65],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(u.Refused):
                    self.release['assets'] = [{**self.asset, field: value}]
                    u.target()

    def test_same_version_and_downgrade_refused(self):
        for installed in ('1.2.0', '1.2.1', '1.10.0', '2.0.0'):
            with self.subTest(installed=installed), patch.object(u, 'version', return_value=installed):
                with self.assertRaises(u.Refused):
                    u.target()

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
