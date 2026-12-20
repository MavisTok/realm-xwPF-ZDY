import sys,os,tempfile,json,datetime as dt,subprocess,socket
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from notifications import maintenance as m
assert not os.path.samefile('/proc/self/ns/net','/proc/1/ns/net') and socket.if_nameindex()==[(1,'lo')]
for d in range(28,32):
 for year,month,n in [(2024,2,29),(2025,2,28),(2025,4,30),(2025,3,31)]:
    assert [k for k in range(1,n+1) if m.due(d,dt.date(year,month,k))]==[min(d,n)]
print('calendar PASS 16')
with tempfile.TemporaryDirectory() as tmp:
 m.D=Path(tmp);now=dt.date(2026,3,1);sent=[]
 c={'nftables':{'family':'inet','table_name':m.T},'notifications':{'email':{'enabled':True,'email_from':'test@example.invalid','status_notifications':{'enabled':True}}},'ports':{'20001':{'enabled':True,'billing_mode':'double','email':'test@example.invalid','expiry':{'expire_date':'2026-03-04'},'counter_key':'10001','quota':{'monthly_limit':'100GB'}}}}
 m.mail(c,'warning',now,sent.append);m.mail(c,'warning',now,sent.append);assert len(sent)==1
 data=b'''table inet port_traffic_monitor {
 counter port_10001_in { packets 2 bytes 9007199254740993 }
 counter port_10001_out { packets 3 bytes 68 }
 quota port_10001_quota { over 107374182400 bytes used 128 bytes }
 chain input {
 tcp dport 20001 counter name "port_10001_in"
 tcp sport 20001 counter name "port_10001_out"
 tcp dport 20001 quota name "port_10001_quota" drop
 }
}
'''
 m.run('nft','-f','-',data=data);m.mail(c,'status',now,sent.append);assert len(sent)==2 and '9007199254740993' in sent[-1]['text'];print('email mock PASS')
 saved=(m.D/'monitor.nft').read_bytes();m.restore(c);assert saved==(m.D/'monitor.nft').read_bytes()
 subprocess.run(['unshare','-n','nft','-f','-'],input=saved,check=True)
 # Exercise boot restore in an independent empty child namespace, with the same private directory.
 subprocess.run(['unshare','-n',sys.executable,'-B','-c',"import sys,json;sys.path.insert(0,sys.argv[1]);from notifications import maintenance as m;m.D=m.Path(sys.argv[2]);m.restore(json.load(sys.stdin))",sys.path[0],tmp],input=json.dumps(c).encode(),check=True)
 assert saved==(m.D/'monitor.nft').read_bytes();print('boot restore, quota, >2^53 and idempotence PASS')
