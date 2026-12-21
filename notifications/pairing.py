"""Per-device SSH credentials. Only public keys cross the Telegram chat."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
import tempfile

import upgrade
from singbox_node import encode, require, write

SSH = Path('/root/.ssh')
HOST_KEY = Path('/etc/ssh/ssh_host_ed25519_key.pub')
PIN = Path(__file__).resolve().parents[1] / 'release.pin'
ID = r'[0-9a-f]{16}'
TTL = 300


def public(value):
    require(re.fullmatch(r'[A-Za-z0-9+/]{68}', value) and
            base64.b64decode(value).startswith(b'\0\0\0\x0bssh-ed25519\0\0\0\x20'),
            '无效的 Ed25519 公钥，请完整复制配对码。')
    return value


def identifier(key):
    return hashlib.sha256(public(key).encode()).hexdigest()[:16]


def private_dir(folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    check = folder.lstat()
    require(stat.S_ISDIR(check.st_mode) and check.st_uid == os.geteuid()
            and not check.st_mode & 0o022, '请检查 SSH 目录类型、所有者和权限。')


def directory(root, token):
    require(re.fullmatch(ID, token), '接入编号无效。')
    return root / 'devices.d' / token


def remove(root, token):
    folder = directory(root, token)
    if not folder.exists():
        return
    require(not folder.is_symlink() and not folder.parent.is_symlink(), '拒绝使用密钥目录软链接。')
    for filename in ('identity', 'identity.pub', 'known_hosts', 'pending.json'):
        (folder / filename).unlink(missing_ok=True)
    folder.rmdir()


def cleanup(root, devices):
    parent = root / 'devices.d'
    if not parent.exists() or parent.is_symlink():
        return
    live = {d.get('key_id') for d in devices.values()}
    for folder in parent.iterdir():
        if folder.name in live or not re.fullmatch(ID, folder.name) or folder.is_symlink():
            continue
        marker = folder / 'pending.json'
        if (marker if marker.exists() else folder).stat().st_mtime + TTL < time.time():
            remove(root, folder.name)


# Only positional arguments vary. Verify the archive before running any downloaded
# code. The final pin step also supports published installers predating auto-pin.
BOOTSTRAP = (
    "bash -ec 'umask 077; export PATH=/usr/sbin:/usr/bin:/sbin:/bin; "
    '(( EUID == 0 )) || { echo "请用 root 执行" >&2; exit 1; }; '
    '(( 10#$3 > $(date +%s) )) || { echo "接入命令已过期" >&2; exit 1; }; '
    "if ! command -v curl >/dev/null || [[ ! -s /etc/ssl/certs/ca-certificates.crt ]]; then "
    "apt-get update -qq; apt-get install -y ca-certificates curl; fi; "
    'd=$(mktemp -d /tmp/dog.XXXXXXXX); trap "rm -rf -- $d" EXIT; cd "$d"; '
    "curl -q -fsSL --proto =https --proto-redir =https --tlsv1.2 --retry 2 "
    "--connect-timeout 12 --max-time 120 -o dog.tgz "
    '"https://github.com/MavisTok/realm-xwPF-ZDY/releases/download/$1/port-traffic-dog.tar.gz"; '
    'echo "$2  dog.tgz" | sha256sum -c -; '
    "tar -xzf dog.tgz --no-same-owner --no-same-permissions; "
    '[[ -f install.sh && ! -L install.sh ]]; echo "$1 $2" > release.pin; '
    'bash ./install.sh --local --join "$3" "$4"; '
    "cd /etc/port-traffic-dog; if [[ ! -e release.pin && ! -L release.pin ]]; then "
    'p=$(mktemp .pin.XXXXXXXX); install -m 600 -o root -g root "$d/release.pin" "$p"; '
    'mv -nT "$p" release.pin; rm -f "$p"; fi\' dog'
)


def begin(root, name, host, port):
    # Prefer the running release, not an independently scheduled future upgrade.
    configured = root / "release.pin"
    source = PIN if os.path.lexists(PIN) else configured
    release = upgrade.read_pin(source) if os.path.lexists(source) else None
    parent = root / "devices.d"
    private_dir(parent)
    # Generate a fresh key even when a device name is reused.
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        identity = Path(tmp) / 'identity'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'dog-device',
                        '-f', str(identity)], capture_output=True, timeout=10, check=True)
        key = public(identity.with_suffix('.pub').read_text().split()[1])
        token = identifier(key)
        folder = directory(root, token)
        folder.mkdir(mode=0o700)
        expires = int(time.time()) + TTL
        identity.rename(folder / 'identity')
        write(folder / 'pending.json', encode(dict(name=name, host=host, port=port, expires=expires)))
    command = f"/usr/local/bin/dog device join {expires} {key}"
    if release:
        command = f"{BOOTSTRAP} {release} {expires} {key}"
    return token, command


def pending(root, token):
    path = directory(root, token) / 'pending.json'
    require(path.is_file(), '配对已结束，请重新添加设备。')
    item = json.loads(path.read_bytes())
    require(time.time() < item['expires'], '接入命令已过期，请重新添加设备。')
    return item


def pin(root, token, receipt):
    parts = receipt.split('.')
    require(len(parts) == 3 and parts[:2] == ['DOG1', token], '配对码与本次接入不匹配。')
    key = public(parts[2])
    path = directory(root, token) / 'known_hosts'
    record = f'dog-{token} ssh-ed25519 {key}\n'.encode()
    require(not path.exists() or path.read_bytes() == record, '主机公钥已变化，请重新接入。')
    write(path, record)


def options(root, token):
    folder = directory(root, token)
    for path in (folder.parent, folder, folder / 'identity', folder / 'known_hosts'):
        info = path.lstat()
        valid = stat.S_ISDIR(info.st_mode) if path in (folder.parent, folder) else (
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        require(valid and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
                '请检查专用密钥目录和文件的类型、所有者与权限。')
    return ['-i', str(folder / 'identity'), '-oIdentitiesOnly=yes',
            '-oIdentityAgent=none', '-oPreferredAuthentications=publickey',
            '-oGlobalKnownHostsFile=/dev/null', '-oCheckHostIP=no', '-oHostKeyAlgorithms=ssh-ed25519',
            '-oHostKeyAlias=dog-' + token, '-oUserKnownHostsFile=' + str(folder / 'known_hosts')]


def line(key, expires=0):
    token = identifier(key)
    limit = time.strftime('expiry-time="%Y%m%d%H%M%S",', time.localtime(expires)) if expires else ''
    phase = ' pending' if expires else ''
    return (f'{limit}restrict,command="/usr/local/bin/dog --device-agent {token}{phase}" '
            f'ssh-ed25519 {key} dog-device-{token}\n').encode()


def authorize(op, token, key=None, expires=0):
    """Only edit the exact forced-command record issued by this installer."""
    require(re.fullmatch(ID, token) and op in ('stage', 'activate', 'revoke'), '接入参数无效。')
    private_dir(SSH)
    path = SSH / 'authorized_keys'
    with (SSH / '.dog.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        require(not path.is_symlink(), '拒绝写入 authorized_keys 软链接。')
        if path.exists():
            info = path.stat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1,
                    '请检查 authorized_keys 的类型和所有者。')
        before = path.read_bytes() if path.exists() else b''
        lines = before.splitlines(keepends=True)
        tag = b' dog-device-' + token.encode()
        matches = [s for s in lines if s.rstrip().endswith(tag)]
        if not matches:
            require(op == 'stage' and identifier(key) == token, '设备授权不存在。')
            require(not any(key.encode() in s.split() for s in lines), '该公钥已另行授权，未改动。')
            after = before + (b'\n' if before and not before.endswith(b'\n') else b'') + line(key, expires)
        else:
            require(len(matches) == 1, '发现重复授权，请人工检查。')
            old = matches[0]
            stored = old.split()[-2].decode()
            base = line(stored)
            staged = re.fullmatch(rb'expiry-time="[0-9]{14}",' + re.escape(base.replace(
                b'" ssh-ed25519 ', b' pending" ssh-ed25519 ')), old)
            require(identifier(stored) == token and (old == base or staged), '已有授权被修改，请人工检查。')
            if op == 'activate' and staged:
                deadline = old.split(b'"')[1].decode()
                require(time.strftime('%Y%m%d%H%M%S') < deadline, '临时授权已过期，请重新接入。')
            if op == 'stage':
                require(key == stored, '接入标识冲突。')
                return
            after = b''.join((base if op == 'activate' else b'') if s == old else s for s in lines)
        if after != before:
            require((path.read_bytes() if path.exists() else b'') == before, '授权文件已变化，请重试。')
            write(path, after)


def join(deadline, key):
    require(re.fullmatch('[0-9]{10}', deadline) and 0 < int(deadline) - time.time() <= TTL + 30,
            '接入命令已过期或时钟不一致，请校时并重新添加。')
    require(HOST_KEY.is_file(), '未找到 OpenSSH Ed25519 主机公钥。')
    host = public(HOST_KEY.read_text().split()[1])
    token = identifier(key)
    authorize('stage', token, key, int(deadline))
    print('已创建临时受限授权。请把下一行完整发给发起接入的 Telegram 机器人，完成设备登记。')
    print(f'DOG1.{token}.{host}')
    print(f'撤销此授权可执行 dog device unjoin {token}')
