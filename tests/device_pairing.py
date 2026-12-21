"""Real ephemeral Ed25519 keys in a sandbox, no SSH connections."""
import contextlib
import hashlib
import html
import io
import json
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'notifications'))
import device as d
from device import pairing as p, Refused


class Pairing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        for target, field, val in (
            (d, "DOG", root),
            (p, "PIN", root / "installed.pin"),
            (p, "SSH", root / ".ssh"),
            (p, "HOST_KEY", root / "host.pub"),
        ):
            item = patch.object(target, field, val)
            item.start()
            self.addCleanup(item.stop)
        p.SSH.mkdir(mode=0o700)
        self.auth = p.SSH / 'authorized_keys'
        self.before = b'# unrelated key\n'
        self.auth.write_bytes(self.before)
        self.panel = d.render('begin', 'hk', '2001:db8::1', '2222')
        self.token = self.panel['target']
        self.folder = p.directory(root, self.token)
        self.deadline, self.key = self.panel['rows'][0][0][2].split()[-2:]
        _, cmd = p.begin(root, 'test', 'localhost', '')
        self.host_key = cmd.split()[-1]
        p.HOST_KEY.write_text('ssh-ed25519 ' + self.host_key + '\n')
        self.receipt = 'DOG1.' + self.token + '.' + self.host_key

    def test_verified_bootstrap(self):
        # Simulate the published installer that only stored the pin in /opt.
        host = self.root / "target"
        host.mkdir()
        installer = self.root / "install.sh"
        installer.write_text(
            'set -eu\nprintf "%s\\n" "$@" > "$TARGET/args"\n'
            'cp release.pin "$TARGET/installed"\n'
        )
        asset = self.root / "asset.tgz"
        with tarfile.open(asset, "w:gz") as archive:
            archive.add(installer, arcname="install.sh")
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()
        release = f"v1.9.1 {digest}\n"
        p.PIN.write_text(release)
        p.PIN.chmod(0o600)
        panel = d.render("begin", "LAX_Pro", "peer.example.org")
        self.assertTrue(panel["command_block"])
        self.assertLess(len(panel["text"]), 4096)
        command = html.unescape(panel["text"].split("<pre>")[1].split("</pre>")[0])
        expires, key = command.split()[-2:]
        self.assertEqual(p.identifier(key), panel["target"])
        # Keep all side effects in the sandbox, even when CI runs as root.
        command = (
            command.replace("EUID == 0", "1")
            .replace("/tmp/dog.", str(host / "dog."))
            .replace("/etc/port-traffic-dog", str(host))
            .replace("-o root -g root", "")
            .replace("apt-get ", "false ")
            .replace("curl -q", "mock_download -q")
        )
        shell = """export TARGET="$PWD"
mock_download() {
    [[ ${!#} == https://github.com/MavisTok/realm-xwPF-ZDY/releases/download/v1.9.1/port-traffic-dog.tar.gz ]] || exit 2
    cp "$TARGET/../asset.tgz" dog.tgz
}
export -f mock_download
"""

        def run(cmd):
            return subprocess.run(
                ["bash", "-c", shell + cmd], cwd=host, capture_output=True
            )

        pin = host / "release.pin"
        result = run(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (host / "args").read_text().splitlines(),
            ["--local", "--join", expires, key],
        )
        self.assertEqual((host / "installed").read_text(), release)
        self.assertEqual(p.upgrade.read_pin(pin), release.strip())
        pin.write_text("v2.0.0 " + "b" * 64 + "\n")
        self.assertEqual(run(command).returncode, 0)
        self.assertTrue(pin.read_text().startswith("v2.0.0 "))
        pin.unlink()
        (host / "args").unlink()
        self.assertNotEqual(run(command.replace(expires, "1000000000")).returncode, 0)
        self.assertNotEqual(run(command.replace(digest, "0" * 64)).returncode, 0)
        self.assertFalse((host / "args").exists())
        self.assertFalse(pin.exists())
        self.assertFalse(list(host.glob("dog.*")))

    def test_configured_release_and_invalid_pin(self):
        pin = self.root / "release.pin"
        pin.write_text("v1.9.1 " + "c" * 64 + "\n")
        pin.chmod(0o600)
        self.assertTrue(
            p.begin(self.root, "test", "localhost", "")[1].startswith("bash -ec ")
        )
        p.PIN.symlink_to(pin)
        with self.assertRaises(Refused):
            p.begin(self.root, "test", "localhost", "")
        p.PIN.unlink()
        pin.write_text("v1.9.1 " + "c" * 64 + "; exit 0\n")
        with self.assertRaises(Refused):
            p.begin(self.root, "test", "localhost", "")

    def test_join_and_revoke(self):
        self.assertEqual(stat.S_IMODE((self.folder/'identity').stat().st_mode), 0o600)
        self.assertNotIn('PRIVATE KEY', json.dumps(self.panel))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            p.join(self.deadline, self.key)
            p.join(self.deadline, self.key)
        self.assertIn(self.receipt, output.getvalue())
        self.assertEqual(self.auth.read_bytes(), self.before + p.line(self.key, int(self.deadline)))
        self.assertIn(b'restrict,command="/usr/local/bin/dog --device-agent ', self.auth.read_bytes())
        self.assertIn(b'expiry-time=', self.auth.read_bytes())
        with patch.object(d, 'machine', return_value='m'):
            with self.assertRaises(Refused):
                d.agent(['revoke', ['0'*16], 'preview', 'm'], self.token)
            with self.assertRaises(Refused):
                d.agent(['nodes', [], 'preview', 'm'], self.token, True)
            with patch.object(p.time, 'strftime', return_value='99991231235959'), self.assertRaises(Refused):
                d.agent(['activate', [self.token], 'preview', 'm'], self.token, True)
            d.agent(['activate', [self.token], 'preview', 'm'], self.token, True)
            self.assertEqual(self.auth.read_bytes(), self.before + p.line(self.key))
            d.agent(['revoke', [self.token], 'preview', 'm'], self.token)
        self.assertEqual(self.auth.read_bytes(), self.before)

    def test_pin_and_register(self):
        with patch.object(d, 'call') as call:
            d.render('pair', self.token, 'DOG1.bad.' + self.key)
            call.assert_not_called()
            call.side_effect = Refused('offline')
            d.render('pair', self.token, self.receipt)
            self.assertEqual(d.registry(), {})
            with self.assertRaises(Refused):
                p.pin(self.root, self.token, 'DOG1.' + self.token + '.' + self.key)
            call.side_effect = [{'machine': 'a'*64}, {'key_id': self.token}]
            d.render('pair', self.token, self.receipt)
            with self.assertRaises(Refused):
                d.render('pair', self.token, self.receipt)
        self.assertEqual(d.registry()['hk']['key_id'], self.token)
        self.assertIn(self.host_key, (self.folder/'known_hosts').read_text())
        with patch.object(d, 'ssh_request', return_value=b'{"result":{}}') as run:
            d.call(d.registry()['hk'], 'info')
            args = run.call_args.args[0]
            self.assertIn('-oStrictHostKeyChecking=yes', args)
            self.assertIn('-oIdentitiesOnly=yes', args)
            self.assertIn('-oIdentityAgent=none', args)
            self.assertIn('-oUserKnownHostsFile=' + str(self.folder/'known_hosts'), args)
            self.assertIn('-oHostKeyAlias=dog-' + self.token, args)
        keyfile = self.folder/'identity'
        keyfile.chmod(0o644)
        with self.assertRaises(Refused):
            p.options(self.root, self.token)
        keyfile.chmod(0o600)
        with patch.object(p.time, 'time', return_value=time.time()+600):
            p.cleanup(self.root, d.registry())
            self.assertTrue(self.folder.is_dir())
        with patch.object(d, 'call', side_effect=Refused('offline')):
            self.assertIn('unjoin ' + self.token, d.forget('hk'))
        self.assertFalse(self.folder.exists())

    def test_expired_cancel_and_invalid(self):
        with patch.object(p.time, 'time', return_value=time.time()+600):
            with self.assertRaises(Refused):
                p.join(self.deadline, self.key)
            with self.assertRaises(Refused):
                d.render('existing', self.token)
            p.cleanup(self.root, {})
            self.assertFalse(self.folder.exists())
        for name, host, port in [('local', 'a', '22'), ('../a', 'a', '22'), ('hk', '-oBad', '22'),
                                 ('hk', 'user:password@host', '22'), ('hk', 'host', '65536')]:
            with self.assertRaises(Refused):
                d.render('begin', name, host, port)
        with self.assertRaises(Refused):
            p.directory(self.root, '../etc')
        with self.assertRaises(Refused):
            p.join(str(int(time.time())+100), self.key+'\nssh-rsa invalid')
        self.assertEqual(self.auth.read_bytes(), self.before)

    def test_preserve_foreign_keys(self):
        modified = p.line(self.key).replace(b'restrict,', b'')
        self.auth.write_bytes(modified)
        with self.assertRaises(Refused):
            p.authorize('revoke', self.token)
        self.assertEqual(self.auth.read_bytes(), modified)
        self.auth.unlink()
        self.auth.symlink_to(p.HOST_KEY)
        with self.assertRaises(Refused):
            p.authorize('stage', self.token, self.key, int(self.deadline))


if __name__ == '__main__':
    unittest.main()
