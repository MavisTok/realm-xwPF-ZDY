"""Fixed maintenance tasks. No URLs, shell fragments or unit names from Telegram."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import stat
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import realm_control as realm
from singbox_node import Refused, require, encode, write

BASE = Path('/opt/port-traffic-dog')
BIN = Path('/usr/local/bin')
UNIT = 'port-traffic-dog-maintenance.service'
TASKS = {'upgrade': '升级流量狗', 'install-realm': '安装 Realm'}


def fetch_release():
    try:
        response = subprocess.run([
            'curl', '-q', '-fsS', '--proto', '=https', '--tlsv1.2', '--connect-timeout', '4',
            '--max-time', '7', '--max-filesize', '1048576',
            'https://api.github.com/repos/MavisTok/realm-xwPF-ZDY/releases/latest',
        ], capture_output=True, check=True, timeout=8)
        return json.loads(response.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise Refused('无法查询 GitHub 最新正式版，请检查网络或 API 限流，未更新。') from error


class UpToDate(Refused):
    pass


def target(installed=None):
    release = fetch_release()
    require(isinstance(release, dict) and release.get('draft') is False and release.get('prerelease') is False,
            'GitHub 未返回正式发布版本。')
    tag = release.get('tag_name')
    pattern = r'(?:0|[1-9][0-9]{0,8})'
    semver = rf'{pattern}\.{pattern}\.{pattern}'
    require(isinstance(tag, str) and re.fullmatch('v' + semver, tag), '发布版本格式无效。')
    assets = release.get('assets')
    require(isinstance(assets, list), '缺少发布附件。')
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get('name') == 'port-traffic-dog.tar.gz']
    require(len(matches) == 1 and matches[0].get('state') == 'uploaded', '流量狗发布包缺失或不唯一。')
    digest = matches[0].get('digest')
    require(isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest), '发布包缺少有效 SHA256。')
    current = version() if installed is None else installed
    require(re.fullmatch(semver, current), '本机版本格式无效。')
    if tag == 'v' + current:
        raise UpToDate(f'流量狗已是最新正式版 {tag}。')
    require(tuple(map(int, tag[1:].split('.'))) > tuple(map(int, current.split('.'))),
            f'本机 v{current} 高于 GitHub {tag}，拒绝自动降级。')
    return f'{tag} {digest[7:]}'


def read_pin(path):
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and info.st_gid == os.getegid()
        and stat.S_IMODE(info.st_mode) == 0o600,
        "发布目标须由本机管理员设置，权限 0600。",
    )
    pin = path.read_bytes().decode("ascii").removesuffix("\n")
    require(
        re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+ [0-9a-f]{64}", pin),
        "发布目标格式无效。",
    )
    return pin


def version():
    script = BASE / 'current/port-traffic-dog.sh'
    match = re.search(rb'^readonly SCRIPT_VERSION="([A-Za-z0-9.+_-]+)"', script.read_bytes(), re.M)
    require(match, '无法读取已安装版本。')
    return match[1].decode()


def check_new_realm():
    # xwPF's interactive installer can replace an existing service or config.
    paths = [BIN / name for name in ('realm', 'pf', 'xwPF.sh')]
    paths += [BIN / 'lib' / (name + '.sh') for name in ('realm', 'rules', 'server', 'ui', 'core')]
    paths += [BIN / 'lib/safe_config.py', Path('/etc/systemd/system/realm.service'), Path('/etc/init.d/realm')]
    require(realm.status()['state'] == 'missing' and not (BIN/'lib').is_symlink()
            and not any(os.path.lexists(path) for path in paths)
            and not realm.ROOT.is_symlink() and (not realm.ROOT.exists() or not any(realm.ROOT.iterdir())),
            '发现已有 Realm 文件、配置或服务。请在服务器上通过 pf 检查，未覆盖。')


def install_realm():
    src = Path(__file__).resolve().parent.parent
    script = src / 'xwPF.sh'
    check_new_realm()
    subprocess.run(['bash', str(script), 'install'], cwd=src, stdin=subprocess.DEVNULL, check=True)
    require(realm.status().get('standard') and (realm.ROOT/'config.json').is_file()
            and os.access(BIN/'realm', os.X_OK) and os.access(BIN/'pf', os.X_OK), 'Realm 安装未完成。')
    # An empty Realm instance exits immediately. Avoid systemd restart loops before the first rule.
    if json.loads((realm.ROOT/'config.json').read_bytes()).get('endpoints') == []:
        realm.systemctl('stop').check_returncode()


def current_job():
    path = BASE / 'maintenance.json'
    if not path.exists():
        return {}
    job = json.loads(path.read_bytes())
    if job['state'] == 'running':
        result = subprocess.run(['systemctl', 'show', '-p', 'ActiveState', '--value', UNIT],
                                capture_output=True, text=True, timeout=4)
        if result.stdout.strip() not in ('active', 'activating', 'deactivating'):
            job['state'] = 'interrupted'
    return job


def handle(action, expected):
    require(action in TASKS or action == 'version', '未知维护任务。')
    require((BASE/'current').is_symlink(), '请先使用本仓库安装命令更新流量狗。')
    with (BASE/'.maintenance.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        job = current_job()
        installed = version()
        if action == 'version':
            text = '流量狗 v' + installed
            if job:
                state = {'running': '执行中', 'success': '已完成', 'failed': '失败', 'interrupted': '中断'}[job['state']]
                text += '\n' + TASKS[job['action']] + ' · ' + state + ' · ' + job['date']
                if job['state'] in ('failed', 'interrupted'):
                    text += '\n请在目标机查看 journalctl -u ' + UNIT
            return dict(text=text, running=job.get('state') == 'running')
        require(job.get('state') != 'running', '已有任务执行中，使用 /version 查看。')
        if action == 'install-realm':
            check_new_realm()
        pin = target(installed) if action == 'upgrade' else ''
        revision = hashlib.sha256(encode([action, pin, installed, str((BASE/'current').resolve()), job.get('id')])).hexdigest()
        if expected == 'preview':
            summary = (f'当前 v{installed}，从 MavisTok/realm-xwPF-ZDY 更新至 {pin}。\n'
                       '保留配置和设备登记，跳过 233boy 与 sing-box。' if action == 'upgrade' else
                       '从 MavisTok/realm-xwPF-ZDY 安装 xwPF 和 Realm，注册 systemd 服务。\n'
                       '完成后请添加规则并启动服务。')
            return dict(revision=revision, summary=summary)
        require(expected == revision, '版本或维护任务已变化，请重新确认。')
        new = dict(id=secrets.token_hex(12), action=action, pin=pin, state='running', date=time.strftime('%F %T %Z'))
        write(BASE/'maintenance.json', encode(new))
        try:
            subprocess.run(['systemd-run', '--quiet', '--collect', '--unit=' + UNIT,
                            '--property=RuntimeMaxSec=600', '--property=UMask=0077',
                            '/usr/bin/python3', '-I', '-B', str(Path(__file__).resolve()), new['id']],
                           capture_output=True, check=True, timeout=8)
        except (OSError, subprocess.SubprocessError) as error:
            write(BASE/'maintenance.json', encode(dict(new, state='failed')))
            raise Refused('无法启动后台任务，请检查 systemd。') from error
        return dict(done=TASKS[action] + '任务已提交，点击「查看进度」核对结果。')


def worker(token):
    path = BASE/'maintenance.json'
    job = json.loads(path.read_bytes())
    require(job['id'] == token and job['state'] == 'running', '任务已失效。')
    try:
        if job['action'] == 'upgrade':
            before = (BASE/'current').resolve()
            require(target() == job['pin'], '发布目标已变化。')
            subprocess.run([str(BIN/'dog'), 'update', '--release', *job['pin'].split(), '--dog-only'], check=True, stdin=subprocess.DEVNULL)
            require((BASE/'current').resolve() != before, '活动版本未切换。')
            subprocess.run([str(BIN/'dog'), '--check-deps'], check=True)
            require('v' + version() == job['pin'].split()[0], '安装版本与确认目标不一致。')
        elif job['action'] == 'install-realm':
            install_realm()
        else:
            raise Refused('未知维护任务。')
    except Exception:
        write(path, encode(dict(job, state='failed')))
        raise
    write(path, encode(dict(job, state='success')))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--latest':
        try:
            print(target(sys.argv[2]))
        except UpToDate as message:
            print(message, file=sys.stderr)
        except Refused as error:
            sys.exit(str(error))
    else:
        worker(sys.argv[1])
