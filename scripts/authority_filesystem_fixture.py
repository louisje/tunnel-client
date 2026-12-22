"""Exercise a real bounded tmpfs in a disposable private mount namespace."""
import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_host_policy import enforce_filesystem


def inside():
    with tempfile.TemporaryDirectory(prefix='l7-fs-') as temporary:
        path = Path(temporary) / 'state'
        path.mkdir(mode=0o700)
        subprocess.run(['mount', '-t', 'tmpfs', '-o', 'size=16M,mode=0700,nosuid,nodev,noexec',
                        'tmpfs', str(path)], check=True)
        try:
            print('MOUNT', enforce_filesystem(path, max_bytes=16 << 20), flush=True)
            payload = path / 'fill'
            try:
                with payload.open('wb', buffering=0) as f:
                    while True:
                        f.write(bytes(1 << 20))
            except OSError as exc:
                if exc.errno != errno.ENOSPC:
                    raise
                print('PASS kernel ENOSPC', flush=True)
            try:
                enforce_filesystem(path, max_bytes=16 << 20)
            except ValueError:
                print('PASS exhausted reserve rejected', flush=True)
            else:
                raise ValueError('exhausted filesystem accepted')
            payload.unlink()
            print('PASS reserve restored', enforce_filesystem(path, max_bytes=16 << 20), flush=True)
        finally:
            subprocess.run(['umount', str(path)], check=True)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'inside':
        inside()
    else:
        subprocess.run(['unshare', '--user', '--map-root-user', '--mount', '--propagation', 'private',
                        '--fork', sys.executable, str(Path(__file__).resolve()), 'inside'], check=True)
