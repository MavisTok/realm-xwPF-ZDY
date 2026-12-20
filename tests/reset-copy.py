import os,sys,socket,subprocess,tempfile,json,datetime as dt,shutil
from pathlib import Path
assert not os.path.samefile('/proc/self/ns/net','/proc/1/ns/net') and socket.if_nameindex()==[(1,'lo')]
root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
 d=Path(tmp);p=d/'port-traffic-dog.sh';p.write_text((root/p.name).read_text().replace('/etc/port-traffic-dog',tmp));(d/'notifications').mkdir();h=d/'notifications/maintenance.py';h.write_text((root/'notifications/maintenance.py').read_text().replace('/etc/port-traffic-dog',tmp));cfg=d/'config.json';k='12001';q={'enabled':True,'monthly_limit':'100GB','reset_day':dt.datetime.now(__import__('zoneinfo').ZoneInfo('Asia/Shanghai')).day};c={'nftables':{'family':'inet','table_name':'port_traffic_monitor'},'ports':{k:{'counter_key':'11001','rule_id':12001,'billing_mode':'double','enabled':True,'quota':q}}};cfg.write_text(json.dumps(c))
 def run(*args,data=None):return subprocess.run(args,input=data,text=True,capture_output=True,check=True,timeout=20).stdout
 run('nft','-f','-',data='''table inet port_traffic_monitor {
 counter port_11001_in { packets 2 bytes 60 }
 counter port_11001_out { packets 3 bytes 68 }
 quota port_11001_quota { over 107374182400 bytes used 128 bytes }
 chain input {
 tcp dport 12001 counter name "port_11001_in"
 tcp sport 12001 counter name "port_11001_out"
 tcp dport 12001 quota name "port_11001_quota" drop
 }
}
''')
 run('bash',p,'--reset-port',k,'scheduled');assert '|12001|128' in (d/'reset_history.log').read_text();a=json.loads(run('nft','-j','list','table','inet','port_traffic_monitor'))['nftables'];assert [o['counter']['bytes'] for o in a if 'counter' in o]==[0,0] and [o['quota'].get('used',0) for o in a if 'quota' in o]==[0];print('scheduled reset, history and quota PASS')
 run('bash','-s',data=p.read_text().rsplit('\nmain "$@"',1)[0]+'\ncreate_port_config 11001 double 0 demo\n');assert json.loads(cfg.read_bytes())['ports']['11001']['counter_key']!='11001';print('old port reuse PASS')
