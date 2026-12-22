"""Privileged disposable ext4 capacity drill in a private mount namespace.

Tests a bounded filesystem and persistence, not per-user kernel quota.
"""
import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def run(*args):
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f'{args[0]}: {p.stderr.strip()}')
    return p.stdout.strip()


def main(uid, gid):
    if os.geteuid() != 0 or uid <= 0 or gid <= 0:
        raise ValueError('root setup and unprivileged test UID required')
    if os.stat('/proc/self/ns/mnt').st_ino == os.stat('/proc/1/ns/mnt').st_ino:
        raise ValueError('private mount namespace required')
    with tempfile.TemporaryDirectory(prefix='l7-ext4-capacity-') as d:
        root = Path(d)
        root.chmod(0o711)
        image, target = root / 'state.img', root / 'mount'
        target.mkdir()
        with image.open('xb') as f:
            os.fchmod(f.fileno(), 0o600)
            os.posix_fallocate(f.fileno(), 0, 32 << 20)
        run('/usr/sbin/mkfs.ext4', '-q', '-F', '-O', '^quota', str(image))
        def mount():
            run('/usr/bin/mount', '-t', 'ext4', '-o', 'loop,nosuid,nodev,noexec', str(image), str(target))
        mounted = False
        try:
            mount()
            mounted = True
            target.chmod(0o777)
            code = """
import errno, os, sys
root = sys.argv[1]
with open(root + '/sentinel', 'xb') as f:
    f.write(b'persisted')
    f.flush()
    os.fsync(f.fileno())
try:
    with open(root + '/fill', 'xb', buffering=0) as f:
        while True:
            f.write(bytes(1024 * 1024))
            os.fsync(f.fileno())
except OSError as e:
    if e.errno != errno.ENOSPC:
        raise
    print('PASS persistent ext4 ENOSPC')
"""
            p = subprocess.run(['/usr/bin/python3.11', '-I', '-B', '-c', code, str(target)],
                user=uid, group=gid, extra_groups=[], capture_output=True, text=True)
            if p.returncode:
                raise RuntimeError(p.stderr)
            print(p.stdout, end='', flush=True)
            run('/usr/bin/umount', str(target))
            mounted = False
            mount()
            mounted = True
            if (target / 'sentinel').read_bytes() != b'persisted':
                raise ValueError('persistent data mismatch')
            fs = os.statvfs(target)
            if fs.f_blocks * fs.f_frsize > 32 << 20:
                raise ValueError('filesystem capacity exceeded')
            print('PASS bounded ext4 remount', fs.f_blocks * fs.f_frsize, flush=True)
        finally:
            if mounted:
                run('/usr/bin/umount', str(target))


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] != '--inside':
        raise SystemExit('explicit isolated invocation required')
    main(int(sys.argv[2]), int(sys.argv[3]))
