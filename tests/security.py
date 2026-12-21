"""Local-only admission, HTTPS transport and bounded agent tests."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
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
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as folder:
            cert, key = (str(Path(folder)/x) for x in ('cert.pem', 'key.pem'))
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                            '-keyout', key, '-out', cert, '-subj', '/CN=localhost',
                            '-addext', 'subjectAltName=IP:127.0.0.1'], check=True, capture_output=True)
            server = HTTPServer(('127.0.0.1', 0), Handler)
            self.addCleanup(server.server_close)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            host = 'https://127.0.0.1:' + str(server.server_port)
            body = '中文 + & 50% "test" \\\nurl = "dummy"'

            def call(url, trusted=True):
                env = dict(os.environ, NO_PROXY='*', no_proxy='*', CONFIG_DIR=folder, BODY=body)
                if trusted:
                    env['CURL_CA_BUNDLE'] = cert
                return subprocess.run(['bash', '-c', 'set -eu; source notifications/telegram-http.sh; '
                                       'tg_http "$1" 123:test sendMessage 4 -d chat_id=1 --data-urlencode "text=$BODY"',
                                       'test', url], env=env, cwd=ROOT, capture_output=True, timeout=8)

            for bad in (host.replace('https:', 'http:'), host+'?bad', host+'\n', 'https://bad@localhost'):
                self.assertNotEqual(call(bad).returncode, 0)
            self.assertNotEqual(call(host, False).returncode, 0)
            self.assertFalse(received)
            self.assertTrue(json.loads(call(host).stdout)['ok'])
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


if __name__ == '__main__':
    unittest.main()
