"""Local maintenance; never contact Telegram or initialize the installer."""
import calendar,datetime as dt,json,os,subprocess,tempfile,sys,fcntl,urllib.request,re
from pathlib import Path
D=Path('/etc/port-traffic-dog')
T='port_traffic_monitor'
def check(b):
    if not b: raise ValueError('inconsistent state')
def atomic(p,data):
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
        f.write(data);f.flush();os.fsync(f.fileno())
    os.replace(f.name,p)
    fd=os.open(p.parent,os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)
def run(*args,data=None):
    return subprocess.run(args,input=data,capture_output=True,check=True,timeout=20).stdout
def read():return json.loads((D/'config.json').read_bytes())
def snapshot(c):
    check(c['nftables']['table_name']==T and c['nftables']['family']=='inet')
    dump=run('nft','-n','list','table','inet',T)
    # Validate the actual reloadable representation in an empty namespace during tests.
    check(dump.startswith(b'table inet port_traffic_monitor {') and dump.count(b'table inet ')==1)
    values={};used=set();now=dt.datetime.now().astimezone().isoformat()
    for p,i in c['ports'].items():
        if p=='00' or not i['enabled']:continue
        k=i['counter_key'];check(re.fullmatch(r'\w+',k) and k not in used);used.add(k)
        v={'input':0,'output':0,'backup_time':now}
        for dr in ['out','in']:
            if dr=='in' and i['billing_mode']!='double':continue
            name=f'port_{k}_{dr}';m=re.search(r'counter '+name+r'\s*\{[^}]*?bytes\s+(\d+)',dump.decode());check(m and f'counter name "{name}"'.encode() in dump);v[dr+'put']=int(m[1])
        if i['quota']['monthly_limit']!='unlimited':check(f'quota name "port_{k}_quota" drop'.encode() in dump)
        values[p]=v
    atomic(D/'traffic_data.json',json.dumps(values).encode())
    atomic(D/'monitor.nft',dump)
    return values
def restore(c):
    if f'table inet {T}' not in run('nft','list','tables').decode().splitlines():
        data=(D/'monitor.nft').read_bytes();check(data.startswith(b'table inet port_traffic_monitor {'))
        run('nft','-c','-f','-',data=data);run('nft','-f','-',data=data)
    snapshot(c)
def due(day,today):return 1<=day<=31 and today.day==min(day,calendar.monthrange(today.year,today.month)[1])
def mail(c,mode,today,sender=None):
    e=c['notifications']['email'];status=mode=='status'
    if not e.get('enabled') or (status and not e['status_notifications'].get('enabled')):return
    vals=snapshot(c) if status else {};sent=json.loads((D/'mail.json').read_bytes()) if (D/'mail.json').exists() else {};failed=False
    for p,i in c['ports'].items():
        if not i.get('email') or not i['enabled'] or p=='00':continue
        exp=i.get('expiry',{}).get('expire_date') or i.get('expiration_date');key=i['counter_key']
        if status:
            v=vals[p];msg=f"流量报告：入站 {v['input']} B，出站 {v['output']} B，配额 {i['quota']['monthly_limit']}，到期 {exp or '未设置'}"
        else:
            if not exp:continue
            days=(dt.date.fromisoformat(exp)-today).days
            if not 0<=days<=3 or sent.get(key)==[exp,str(today)] or i.get('last_warning_date')==str(today):continue
            msg=f'租期提醒：到期日 {exp}，请联系管理员。'
        body={'from':e['email_from'],'to':[i['email']],'subject':f"{e.get('server_name','')} 端口 {p} 通知",'text':msg}
        try:
            if sender:sender(body)
            else:
                req=urllib.request.Request('https://api.resend.com/emails',json.dumps(body).encode(),{'Authorization':'Bearer '+e['resend_api_key'],'Content-Type':'application/json','User-Agent':'traffic-dog/1'})
                with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect()).open(req,timeout=10) as r:check(json.load(r).get('id'))
            if not status:sent[key]=[exp,str(today)];atomic(D/'mail.json',json.dumps(sent).encode())
        except Exception:failed=True
    check(not failed)
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None
def install_cron(c):
    """仅替换流量狗管理的行。保留其他任务、环境变量和既有邮件推送时间。"""
    result = subprocess.run(['crontab', '-l'], env={**os.environ, 'LC_ALL': 'C'},
                            capture_output=True, timeout=15)
    if (result.returncode or result.stderr) and not (
            result.returncode == 1 and not result.stdout and result.stderr.strip() == b'no crontab for root'):
        raise RuntimeError('crontab')
    previous = result.stdout.decode()
    lines = []
    actions = r'(?:restore-monitoring|collect-vps-traffic|snapshot|check-expiry|telegram-poll|reset-port|send-(?:telegram|webhook)-status)'
    schedule = r'^\s*(?:@\w+|(?:\S+\s+){4}\S+)\s+(?:(?:/bin/)?bash\s+)?'
    script = r'(?:/usr/local/bin/dog|(?:/[^\s]+/)?port-traffic-dog\.sh)'
    managed = re.compile(schedule + script + r'\s+--' + actions + r'(?=\s|$)')
    mail_task = re.compile('(' + schedule + ')' + script + r'(?=\s+--(?:mail-warning|send-email-status|send-status)\b)')
    for line in previous.splitlines():
        if not line.lstrip().startswith('#'):
            if managed.match(line):
                continue
            line = mail_task.sub(r'\1/usr/local/bin/dog', line)
        lines.append(line)

    def task(when, args, label):
        lines.append(f'{when} /usr/local/bin/dog --{args} >/dev/null 2>&1  # 端口流量狗{label}')

    task('@reboot', 'restore-monitoring', '开机自恢复')
    task('* * * * *', 'collect-vps-traffic', '整机流量采集')
    task('*/5 * * * *', 'snapshot', '监控快照')
    task('5 0 * * *', 'check-expiry', '截止日期检查')
    notifications = c.get('notifications', {})
    if notifications.get('telegram', {}).get('control', {}).get('enabled'):
        task('* * * * *', 'telegram-poll', 'Telegram管理')
    schedules = {'1m': '* *', '15m': '*/15 *', '30m': '*/30 *', '1h': '0 *',
                 '2h': '0 */2', '6h': '0 */6', '12h': '0 */12', '24h': '0 0'}
    for name in ('telegram', 'webhook'):
        settings = notifications.get(name, {}).get('status_notifications', {})
        if settings.get('enabled'):
            task(schedules[settings.get('interval', '1h')] + ' * * *', f'send-{name}-status', name.title() + '通知')
    for port, item in c['ports'].items():
        quota = item.get('quota', {})
        if quota.get('enabled') and quota.get('monthly_limit') != 'unlimited' and quota.get('reset_day'):
            day = int(quota['reset_day'])
            check(1 <= day <= 31 and re.fullmatch(r'[0-9]+(?:[,-][0-9]+)*', port))
            dom = str(day) if day <= 28 else '28-31'
            task(f'5 0 {dom} * *', f'reset-port {port} scheduled', '自动重置端口' + port)
    updated = '\n'.join(lines) + '\n'
    if previous != updated:
        current = subprocess.run(['crontab', '-l'], env={**os.environ, 'LC_ALL': 'C'},
                                 capture_output=True, timeout=15)
        check((current.returncode, current.stdout, current.stderr) ==
              (result.returncode, result.stdout, result.stderr))
        run('crontab', '-', data=updated.encode())

def main(mode):
    from zoneinfo import ZoneInfo
    os.umask(0o077);today=dt.datetime.now(ZoneInfo('Asia/Shanghai')).date()
    if mode=='due':
        q=read()['ports'][sys.argv[2]]['quota'];sys.exit(0 if q['enabled'] and q['monthly_limit']!='unlimited' and due(int(q['reset_day']),today) else 1)
    with (D/'.restore.lock').open('a') as a,(D/'.traffic.lock').open('a') as b:
        for lock in (a,b):fcntl.flock(lock,fcntl.LOCK_EX)
        c=read()
        if mode=='install-cron':install_cron(c)
        elif mode=='restore':restore(c)
        elif mode=='snapshot':snapshot(c)
        elif mode in ('status','warning'):mail(c,mode,today)
        else:raise ValueError()
if __name__=='__main__':
    try:main(sys.argv[1])
    except Exception as e:print('maintenance failed:',type(e).__name__,file=sys.stderr);sys.exit(2)
