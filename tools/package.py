"""Build deterministic archives from the checked-out sources, without git metadata."""
import gzip
import hashlib
import io
from pathlib import Path
import re
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'dist'


def pack(name, files):
    with (OUT/name).open('wb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode='w|') as tar:
            for rel in sorted(files):
                path = ROOT / rel
                if path.is_symlink() or not path.is_file():
                    raise ValueError(rel)
                data = path.read_bytes()
                entry = tarfile.TarInfo(rel)
                entry.size = len(data)
                entry.mode = 0o755 if rel.endswith('.sh') else 0o644
                tar.addfile(entry, io.BytesIO(data))


def main():
    version = re.search(r'^readonly SCRIPT_VERSION="([0-9.]+)"',
                        (ROOT/'port-traffic-dog.sh').read_text(), re.M)[1]
    if sys.argv[1:] and sys.argv[1:] != ['v' + version]:
        sys.exit('Tag and dog version differ')
    OUT.mkdir(exist_ok=True)
    pf = ['LICENSE', 'xwPF.sh', 'xwFailover.sh', 'xw_realm_OCR.sh', 'speedtest.sh',
          'lib/safe_config.py', 'docs/realm.md', 'docs/security.md']
    pf += ['lib/' + name + '.sh' for name in ('core', 'server', 'realm', 'rules', 'ui')]
    dog = pf + ['install.sh', 'port-traffic-dog.sh', 'CHANGELOG.md', 'docs/port-traffic-dog-README.md']
    dog += ['notifications/' + f for f in (
        'device.py', 'install-singbox.sh', 'maintenance.py', 'outbound.py', 'pairing.py',
        'realm_control.py', 'singbox_node.py', 'telegram-control.sh', 'telegram-http.sh',
        'telegram-menu.sh', 'telegram-node.sh', 'telegram-users.sh', 'telegram.sh',
        'telegram_guard.py', 'upgrade.py', 'webhook.sh')]
    pack('xwPF.tar.gz', pf)
    pack('port-traffic-dog.tar.gz', dog)
    (OUT/'install.sh').write_bytes((ROOT/'install.sh').read_bytes())
    with (OUT/'SHA256SUMS').open('w') as manifest:
        for name in ('install.sh', 'port-traffic-dog.tar.gz', 'xwPF.tar.gz'):
            print(hashlib.sha256((OUT/name).read_bytes()).hexdigest(), ' ' + name, file=manifest)


if __name__ == '__main__':
    main()
