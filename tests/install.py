"""Offline installer checks. No root, network or writes to the host crontab."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dog_maintenance', root / 'notifications/maintenance.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {'ports': {'00': {}}, 'nftables': {'table_name': m.T, 'family': 'inet'}}
        self.cron = b''
        self.writes = 0

    def crontab(self, args, **kwargs):
        if args == ['crontab', '-l']:
            if self.cron:
                return subprocess.CompletedProcess(args, 0, self.cron, b'')
            return subprocess.CompletedProcess(args, 1, b'', b'no crontab for root\n')
        self.assertEqual(tuple(args), ('crontab', '-'))
        self.writes += 1
        self.cron = kwargs['input']
        return subprocess.CompletedProcess(args, 0, b'', b'')

    def test_fresh(self):
        with patch.object(m.subprocess, 'run', self.crontab):
            m.install_cron(self.cfg)
            m.install_cron(self.cfg)
        self.assertEqual(self.writes, 1)
        self.assertEqual(self.cron.count(b'/usr/local/bin/dog '), 4)
        dump = b'table inet port_traffic_monitor {\n}\n'
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'D', Path(folder)), \
                patch.object(m, 'run', return_value=dump):
            self.assertEqual(m.snapshot(self.cfg), {})
            self.assertEqual((m.D/'monitor.nft').read_bytes(), dump)
            self.assertEqual(json.loads((m.D/'traffic_data.json').read_text()), {})

    def test_upgrade(self):
        untouched = b'PATH=/custom\n# 0 0 * * * /usr/local/bin/dog --snapshot\n0 2 * * * /opt/other/dog --snapshot\n'
        self.cron = untouched + b'''@reboot /legacy/port-traffic-dog.sh --restore-monitoring
* * * * * /legacy/port-traffic-dog.sh --telegram-poll
5 0 28 * * /legacy/port-traffic-dog.sh --reset-port 443
0 1 * * * /legacy/port-traffic-dog.sh --send-email-status
'''
        self.cfg['notifications'] = {'telegram': {'control': {'enabled': True}}}
        self.cfg['ports']['443'] = {'quota': {'enabled': True, 'monthly_limit': '1TB', 'reset_day': 31}}
        with patch.object(m.subprocess, 'run', self.crontab):
            m.install_cron(self.cfg)
            m.install_cron(self.cfg)
        self.assertEqual(self.writes, 1)
        self.assertTrue(self.cron.startswith(untouched))
        self.assertNotIn(b'/legacy/', self.cron)
        self.assertEqual(self.cron.count(b'--telegram-poll'), 1)
        self.assertIn(b'5 0 28-31 * * /usr/local/bin/dog --reset-port 443 scheduled', self.cron)
        self.assertIn(b'0 1 * * * /usr/local/bin/dog --send-email-status', self.cron)

    def test_empty_crontab_requires_exact_diagnostic(self):
        for code, msg in [(2, b'no crontab for root'), (1, b'no crontab for root\nread error'),
                          (1, b''), (0, b'warning')]:
            failure = subprocess.CompletedProcess([], code, b'', msg)
            with patch.object(m.subprocess, 'run', return_value=failure) as run:
                with self.assertRaises(RuntimeError):
                    m.install_cron(self.cfg)
                self.assertEqual(run.call_count, 1)

    def test_cron_error_and_concurrent_change(self):
        ok = subprocess.CompletedProcess([], 0, b'old', b'')
        error = subprocess.CompletedProcess([], 1, b'', b'permission denied')
        with patch.object(m.subprocess, 'run', side_effect=[error, ok, error]):
            with self.assertRaises(RuntimeError):
                m.install_cron(self.cfg)
            with self.assertRaises(ValueError):
                m.install_cron(self.cfg)


if __name__ == '__main__':
    unittest.main()
