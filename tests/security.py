"""Local-only admission, HTTPS transport and bounded agent tests."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import io
import tarfile
import hashlib
from unittest.mock import patch
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'notifications'))
import device
import telegram_guard as g


def msg(i, who=1, text='/menu'):
    return {'update_id': i, 'message': {'from': {'id': who, 'is_bot': False}, 'date': 1000,
            'text': text, 'chat': {'type': 'private', 'id': who}}}


class Security(unittest.TestCase):
    def setUp(self):
        self.control = dict(admin_id='1', viewers={'2': {}, '3': {}}, since=900, offset=0)
        self.state = {}

    def admit(self, batch, now=1000):
        return g.admit(batch, self.control, 123, now, self.state)

    def test_buckets_and_recovery(self):
        self.admit([msg(i, 4, '/id') for i in range(10)])
        self.admit([msg(i, i+100, '/start') for i in range(10, 20)])
        self.assertEqual(len(self.state['events']), 6)
        self.assertEqual(self.state['limited'], 14)
        self.admit([msg(i, 2) for i in range(20, 40)])
        self.assertEqual(self.state['limited'], 19)
        self.assertEqual(self.admit([msg(40, 3), msg(41)]), [(40, msg(40, 3)), (41, msg(41))])
        for i in range(3):
            self.admit([msg(50+i*20+j) for j in range(20)])
        self.assertEqual(self.admit([msg(120)]), [(120, None)])
        self.assertEqual(self.admit([msg(121)], 1060), [(121, msg(121))])

    def test_skip_and_cursor(self):
        batch = [msg(i) for i in range(9)]
        batch[0]['message']['via_bot'] = {}
        batch[1]['message']['business_connection_id'] = 'other'
        batch[2]['message']['text'] += '\u202e'
        batch[3]['message']['date'] = 880
        batch[4]['message']['chat']['type'] = 'group'
        batch[5]['message']['forward_origin'] = {}
        batch[6]['message']['from']['is_bot'] = True
        batch[8] = msg(8, 88, '/delete 443')
        self.assertEqual(self.admit(batch), [(7, msg(7)), (8, None)])
        self.assertEqual(self.state['rejected'], 8)
        self.control['offset'] = 9
        self.assertFalse(self.admit(batch))
        self.control['since'] = 1001
        self.assertEqual(self.admit([msg(9)]), [(9, None)])

    def test_callback(self):
        query = {'id': '1234', 'data': 'dog:8:1', 'from': {'id': 1, 'is_bot': False},
                 'message': dict(msg(1)['message'], message_id=42, edit_date=1000)}
        query['message']['from'] = {'id': 123, 'is_bot': True}
        update = dict(update_id=2, callback_query=query)
        self.assertEqual(self.admit([update]), [(2, update)])
        query['message']['from']['id'] = 321
        self.assertEqual(self.admit([update]), [(2, None)])

    def test_agent_limits(self):
        r, w = os.pipe()
        with os.fdopen(r, 'rb') as reader, os.fdopen(w, 'wb', buffering=0) as writer:
            with self.assertRaises(device.Refused):
                device.read_line(reader, 10, time.monotonic()+0.03)
            writer.write(b'abcdefghijkl\n')
            with self.assertRaises(device.Refused):
                device.read_line(reader, 10, time.monotonic()+1)
        with self.assertRaises(device.Refused):
            device.ssh_request([sys.executable, '-c', 'print("x"*1100000)'], b'test\n', 5)

    def test_https(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())))
                self.send_response(302 if self.path.startswith('/redirect/') else 200)
                if self.path.startswith('/redirect/'):
                    self.send_header('Location', '/unexpected')
                payload = b'{"ok":true}'
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as folder:
            def openssl(*args):
                subprocess.run(['openssl', *args], cwd=folder, check=True, capture_output=True)

            # Use a private test CA and a distinct server certificate with an IP SAN.
            openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-keyout', 'ca.key', '-out', 'ca.pem', '-subj', '/CN=Dog Test CA',
                    '-addext', 'basicConstraints=critical,CA:TRUE',
                    '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
            openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'server.key',
                    '-out', 'server.csr', '-subj', '/CN=localhost')
            (Path(folder)/'server.ext').write_text(
                'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n'
                'extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n')
            openssl('x509', '-req', '-in', 'server.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key',
                    '-set_serial', '2', '-days', '1', '-extfile', 'server.ext', '-out', 'server.pem')
            server = HTTPServer(('127.0.0.1', 0), Handler)
            self.addCleanup(server.server_close)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(Path(folder)/'server.pem', Path(folder)/'server.key')
            server.socket = context.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            host = 'https://127.0.0.1:' + str(server.server_port)
            body = '中文 + & 50% "test" \\\nurl = "dummy"'

            def call(url, trusted=True):
                env = dict(os.environ, NO_PROXY='*', no_proxy='*', CONFIG_DIR=folder, BODY=body)
                if trusted:
                    env['CURL_CA_BUNDLE'] = str(Path(folder)/'ca.pem')
                return subprocess.run(['bash', '-c', 'set -eu; source notifications/telegram-http.sh; '
                                       'curl() { command curl "$@" --show-error; }; '
                                       'tg_http "$1" 123:test sendMessage 4 -d chat_id=1 --data-urlencode "text=$BODY"',
                                       'test', url], env=env, cwd=ROOT, capture_output=True, timeout=8)

            for bad in (host.replace('https:', 'http:'), host+'?bad', host+'\n', 'https://bad@localhost'):
                self.assertNotEqual(call(bad).returncode, 0)
            self.assertNotEqual(call(host).returncode, 0)
            (Path(folder)/'.allow-private-proxy').mkdir()
            self.assertNotEqual(call(host, False).returncode, 0)
            self.assertFalse(received)
            response = call(host)
            self.assertEqual(response.returncode, 0, response.stderr.decode(errors='replace'))
            self.assertTrue(json.loads(response.stdout)['ok'])
            path, data = received[0]
            self.assertEqual(path, '/bot123:test/sendMessage')
            self.assertEqual(data['text'], [body])
            self.assertEqual(data['protect_content'], ['true'])
            self.assertEqual(json.loads(data['link_preview_options'][0]), {'is_disabled': True})
            call(host+'/redirect')
            self.assertEqual(len(received), 2)
            (Path(folder)/'.remote-locked').mkdir()
            self.assertNotEqual(call(host).returncode, 0)
            self.assertEqual(len(received), 2)


class Hardening(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.marker = self.base / 'executed'
        self.config = dict(nftables=dict(family='inet', table_name='port_traffic_monitor'),
                           ports={'80,443-444': dict(enabled=True, counter_key='g11', rule_id=11)})
        self.rule = device.realm.create_rule('1', '8443', 'example.org', '443', 'tcp')
        self.metadata = b'EXPORT_TIME=2026-12-20 19:00:00\nSCRIPT_VERSION=v2.3.4\nRULES_COUNT=1\n'

    def shell(self, script, *args, ok=True):
        result = subprocess.run(['bash', '-c', script, str(ROOT/'port-traffic-dog.sh'), *args],
                                env=dict(os.environ, CONFIG_DIR=str(self.base), TEST_MARKER=str(self.marker)), cwd=ROOT,
                                capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        self.assertFalse(self.marker.exists())
        return result.stdout

    def test_rule_and_metadata(self):
        rule = self.base/'rule-1.conf'
        meta = self.base/'metadata.txt'
        rule.write_bytes(self.rule)
        meta.write_bytes(self.metadata)
        self.shell('source lib/core.sh; read_rule_file "$1" && parse_kv_file "$2" metadata && '
                   '[[ $REMOTE_PORT == 443 && $RULES_COUNT == 1 ]]', rule, meta)
        for bad in (f'$(touch {self.marker})', 'bad"quote', 'bad\\escape', 'bad\nENABLED="true"', chr(96)):
            rule.write_bytes(self.rule.replace(b'RULE_NOTE=""', f'RULE_NOTE="{bad}"'.encode()))
            self.shell('source lib/core.sh; read_rule_file "$1"', rule, ok=False)
            meta.write_bytes(self.metadata + f'EXPORT_HOST="{bad}"\n'.encode())
            self.shell('source lib/core.sh; parse_kv_file "$1" metadata', meta, ok=False)
        rule.write_bytes(self.rule)
        self.shell('source lib/core.sh; edit_rule "$1" RULE_NOTE "$2"', rule, 'bad"quote', ok=False)
        self.assertEqual(rule.read_bytes(), self.rule)
        rule.unlink()
        rule.symlink_to(meta)
        self.shell('source lib/core.sh; read_rule_file "$1"', rule, ok=False)

    def test_ocr_input(self):
        f = self.base/'config.json'
        for value in ('ws;path=/ws', f'ws;host=$(touch {self.marker})', 'ws;path=/a"b', 'tls;sni=x\n'):
            f.write_text(json.dumps({'endpoints': [dict(listen='[::]:8443', remote='example.org:443',
                                                         remote_transport=value)]}))
            self.shell('python3 -I -B lib/safe_config.py ocr "$1"', f, ok=value == 'ws;path=/ws')

    def test_render_and_connectivity(self):
        (self.base/'rule-1.conf').write_bytes(self.rule)
        raw = self.shell('source lib/core.sh; source lib/rules.sh; source lib/realm.sh; '
                         'RULES_DIR=$1; generate_endpoints_from_rules', self.base)
        self.assertEqual(json.loads('['+raw+']')[0]['remote'], 'example.org:443')
        self.shell('source lib/core.sh; timeout(){ touch "$TEST_MARKER"; }; '
                   'check_connectivity "$1" 443', 'invalid host', ok=False)

    def archive(self, files, kind='dog', ok=True):
        filename = self.base/'test.tar.gz'
        with tarfile.open(filename, 'w:gz') as tar:
            for name, data in files:
                info = tarfile.TarInfo(name)
                info.mode = 0o777
                if isinstance(data, bytes) and len(data) == 1:
                    info.type = data
                    info.linkname = str(self.marker)
                    tar.addfile(info)
                else:
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
        with tempfile.TemporaryDirectory(dir=self.base) as dest:
            self.shell('python3 -I -B lib/safe_config.py extract "$1" "$2" "$3"', filename, dest, kind, ok=ok)
            if ok:
                self.assertEqual((Path(dest)/files[0][0]).stat().st_mode & 0o777, 0o600)

    def test_archive(self):
        prefix = 'port-traffic-dog-config/'
        good = (prefix+'config.json', json.dumps(self.config).encode())
        self.archive([good])
        self.archive([(good[0], b'{"ports":{},' + good[1][1:])], ok=False)
        for path, data in [('../executed', b'bad'), (str(self.marker), b'bad'),
                           (prefix+'../executed', b'bad'), good,
                           *((prefix+'file', kind) for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE,
                                                              tarfile.FIFOTYPE, tarfile.CHRTYPE))]:
            self.archive([good, (path, data)], ok=False)
        self.archive([('xwPF_config/metadata.txt', self.metadata),
                      ('xwPF_config/rules/rule-1.conf', self.rule)], 'realm')
        self.archive([('xwPF_config/metadata.txt', self.metadata),
                      ('xwPF_config/rules/rule-1.conf', self.rule+b'PATH="/bin"\n')], 'realm', False)

    def test_schema_and_redaction(self):
        name = 'port-traffic-dog-config/config.json'
        for key in ('0', '65536', '443-80', '80;drop', '80,80', '80-', '80\n'):
            data = dict(self.config, ports={key: dict(enabled=True)})
            self.archive([(name, json.dumps(data).encode())], ok=False)
        data = dict(self.config, nftables=dict(family='ip', table_name='bad'))
        self.archive([(name, json.dumps(data).encode())], ok=False)
        path = self.base/'config.json'
        data = dict(self.config, notifications=dict(telegram=dict(bot_token='secret', control=dict(admin_id='secret')),
                    webhook=dict(webhook_url='secret'), email=dict(resend_api_key='secret')))
        path.write_text(json.dumps(data))
        result = self.shell('source <(sed \'/^main "\\$@"/,$d\' port-traffic-dog.sh); '
                            'validate_import_config "$1" && redact_config "$1"', path)
        self.assertNotIn('secret', result)
        self.assertNotIn('control', json.loads(result)['notifications']['telegram'])

    def test_webhook(self):
        config = self.base / 'config.json'
        config.write_text(json.dumps(dict(notifications=dict(webhook=dict(
            webhook_url='https://8.8.8.8/hook?key=private-key')))))
        script = r"""
source notifications/webhook.sh
CONFIG_FILE="$CONFIG_DIR/config.json"
log_notification() { :; }
curl() {
    printf '%s\n' "$@" > "$CONFIG_DIR/argv"
    while (( $# )); do
        if [[ $1 == --config ]]; then cat "$2" > "$CONFIG_DIR/curl"; break; fi
        shift
    done
    cat > "$CONFIG_DIR/payload"
    echo '{"errcode":0}'
}
send_webhook_message 'confidential'
"""
        marker = self.base/'.remote-locked'
        marker.mkdir()
        self.shell(script, ok=False)
        self.assertFalse((self.base/'argv').exists())
        marker.rmdir()
        self.shell(script)
        argv = (self.base/'argv').read_text()
        self.assertNotIn('private-key', argv)
        self.assertNotIn('confidential', argv)
        self.assertIn('private-key', (self.base/'curl').read_text())
        self.assertIn('confidential', (self.base/'payload').read_text())
        self.assertIn('--connect-to', argv)

    def test_outbound_policy(self):
        import outbound
        for host in ('127.0.0.1', '[::1]', '10.0.0.1', '169.254.169.254', 'user@8.8.8.8', '8.8.8.8"'):
            with self.assertRaises((ValueError, OSError)):
                outbound.destination('https://' + host, 'webhook')
        answers = [(None, None, None, None, (ip, 443)) for ip in ('8.8.8.8', '127.0.0.1')]
        with patch.object(outbound.socket, 'getaddrinfo', return_value=answers):
            with self.assertRaises(ValueError):
                outbound.destination('https://example.org', 'telegram')

    def test_release_hash(self):
        archive = self.base/'asset'
        archive.write_bytes(b'not verified')
        self.shell('source lib/core.sh; source lib/realm.sh; uname(){ echo x86_64; }; '
                   'tar(){ touch "$TEST_MARKER"; }; stage_realm "$1" "$2"', archive, self.marker, ok=False)
        self.shell('source <(sed \'/^main "\\$@"/,$d\' install.sh); trap cleanup EXIT; '
                   'tag=v1.9.1; digest=$1; curl(){ echo changed > "$work/dog.tgz"; }; '
                   'tar(){ touch "$TEST_MARKER"; }; download', hashlib.sha256(b'original').hexdigest(), ok=False)

    def test_realm_unit_ownership(self):
        script = r"""
source lib/core.sh
source lib/realm.sh
INIT_SYSTEM=systemd
SYSTEMD_PATH=$1
systemctl() {
    printf 'LoadState=%s\nFragmentPath=%s\nDropInPaths=%s\n' "$state" "$fragment" "$overrides"
}
state=not-found fragment='' overrides=''
realm_unit_compatible || exit 1
state=loaded fragment=$1
render_realm_unit > "$1"
realm_unit_compatible || exit 1
overrides=/etc/custom
if realm_unit_compatible; then exit 1; fi
overrides=''
echo 'Environment=custom' >> "$1"
! realm_unit_compatible
"""
        self.shell(script, self.base/'realm.service')

    def test_generated_services(self):
        for filename, user in [('lib/realm.sh', 'realm'), ('notifications/install-singbox.sh', 'sing-box')]:
            unit = (ROOT/filename).read_text().split('[Service]')[1].split('[Install]')[0].splitlines()
            for item in ('User='+user, 'Group='+user, 'NoNewPrivileges=true', 'ProtectSystem=strict',
                         'CapabilityBoundingSet=CAP_NET_BIND_SERVICE', 'ProtectHome=true'):
                self.assertIn(item, unit)


if __name__ == '__main__':
    unittest.main()
