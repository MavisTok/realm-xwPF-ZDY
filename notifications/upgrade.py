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
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import realm_control as realm
from singbox_node import Refused, require, encode, write

BASE = Path('/opt/port-traffic-dog')
BIN = Path('/usr/local/bin')
UNIT = 'port-traffic-dog-maintenance.service'
TASKS = {'upgrade': '升级流量狗', 'install-realm': '安装 Realm'}
REALM_URL = 'https://raw.githubusercontent.com/MavisTok/realm-xwPF-ZDY/main/xwPF.sh'


def version():
    script = BASE / 'current/port-traffic-dog.sh'
    match = re.search(rb'^readonly SCRIPT_VERSION="([A-Za-z0-9.+_-]+)"', script.read_bytes(), re.M)
    require(match, '无法读取已安装版本。')
    return match[1].decode()


def check_new_realm():
    # xwPF's interactive installer can replace an existing service or config.
    paths = [BIN / name for name in ('realm', 'pf', 'xwPF.sh')]
    paths += [BIN / 'lib' / (name + '.sh') for name in ('realm', 'rules', 'server', 'ui', 'core')]
    paths += [Path('/etc/systemd/system/realm.service'), Path('/etc/init.d/realm')]
    require(realm.status()['state'] == 'missing' and not (BIN/'lib').is_symlink()
            and not any(os.path.lexists(path) for path in paths)
            and not realm.ROOT.is_symlink() and (not realm.ROOT.exists() or not any(realm.ROOT.iterdir())),
            '发现已有 Realm 文件、配置或服务。请在服务器上通过 pf 检查，未覆盖。')


def install_realm():
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / 'xwPF.sh'
        subprocess.run(['curl', '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
                        '--max-time', '60', REALM_URL, '-o', str(script)], check=True)
        subprocess.run(['bash', '-n', str(script)], check=True)
        check_new_realm()
        subprocess.run(['bash', str(script), 'install'], cwd=tmp, stdin=subprocess.DEVNULL, check=True)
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
        revision = hashlib.sha256(encode([action, installed, str((BASE/'current').resolve()), job.get('id')])).hexdigest()
        if expected == 'preview':
            summary = (f'当前 v{installed}，从 MavisTok/realm-xwPF-ZDY 的 main 更新流量狗。\n'
                       '保留配置和设备登记，跳过 233boy 与 sing-box。' if action == 'upgrade' else
                       '从 MavisTok/realm-xwPF-ZDY 安装 xwPF 和 Realm，注册 systemd 服务。\n'
                       '完成后请添加规则并启动服务。')
            return dict(revision=revision, summary=summary)
        require(expected == revision, '版本或维护任务已变化，请重新确认。')
        new = dict(id=secrets.token_hex(12), action=action, state='running', date=time.strftime('%F %T %Z'))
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
            subprocess.run([str(BIN/'dog'), 'upgrade'], check=True, stdin=subprocess.DEVNULL)
            require((BASE/'current').resolve() != before, '活动版本未切换。')
            subprocess.run([str(BIN/'dog'), '--check-deps'], check=True)
            version()
        elif job['action'] == 'install-realm':
            install_realm()
        else:
            raise Refused('未知维护任务。')
    except Exception:
        write(path, encode(dict(job, state='failed')))
        raise
    write(path, encode(dict(job, state='success')))


if __name__ == '__main__':
    worker(sys.argv[1])
