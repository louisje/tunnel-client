"""Privileged, isolated ext4 user-quota drill. Never run on an existing device.

Launch only after authorization:
  sudo unshare --mount --propagation private --fork /usr/bin/python3.11 -I -B PATH --inside UID GID
The fixture creates a disposable image and checks the kernel quota after remount.
"""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import shutil
import tempfile


class Dqblk(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in
                ('bhard', 'bsoft', 'space', 'ihard', 'isoft', 'inodes', 'btime', 'itime')] + [
                ('valid', ctypes.c_uint32)]


def quota(device, uid, operation, data):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.quotactl.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
    libc.quotactl.restype = ctypes.c_int
    command = ctypes.c_int((operation << 8) | 0).value  # USRQUOTA
    if libc.quotactl(command, os.fsencode(device), uid, ctypes.byref(data)):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def run(*args):
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout.strip()


def inside(uid, gid):
    if os.geteuid() != 0 or uid <= 0 or gid <= 0:
        raise ValueError('root namespace setup and non-root test identity required')
    if os.stat('/proc/self/ns/mnt').st_ino == os.stat('/proc/1/ns/mnt').st_ino:
        raise ValueError('private mount namespace required')
    with tempfile.TemporaryDirectory(prefix='l7-ext4-quota-') as d:
        root = Path(d)
        image, mount = root / 'state.img', root / 'mount'
        mount.mkdir()
        # The loop device is allocated only for this new image.
        with image.open('xb') as f:
            os.fchmod(f.fileno(), 0o600)
            os.posix_fallocate(f.fileno(), 0, 64 << 20)
        run(shutil.which('mkfs.ext4'), '-q', '-F', '-O', 'quota', str(image))
        mounted = False
        def attach():
            run(shutil.which('mount'), '-t', 'ext4', '-o', 'loop,usrquota,nosuid,nodev,noexec',
                str(image), str(mount))
        try:
            attach()
            mounted = True
            device = run(shutil.which('findmnt'), '-n', '-o', 'SOURCE', '--target', str(mount))
            if not device.startswith('/dev/loop'):
                raise ValueError('unexpected loop device')
            limits = Dqblk(bhard=8192, bsoft=8192, valid=1)
            quota(device, uid, 0x800008, limits)  # Q_SETQUOTA, QIF_BLIMITS
            mount.chmod(0o777)
            # Parent temporary directory is private; grant traverse only for this drill.
            root.chmod(0o711)
            code = """
import errno, os, sys
p = sys.argv[1]
try:
    with open(p, 'xb', buffering=0) as f:
        for _ in range(16):
            f.write(bytes(1024 * 1024))
        os.fsync(f.fileno())
except OSError as e:
    if e.errno != errno.EDQUOT:
        raise
    print('PASS kernel EDQUOT', flush=True)
else:
    raise ValueError('quota did not reject writes')
"""
            proc = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(mount / 'fill')],
                                  preexec_fn=lambda: (os.setgroups([]), os.setgid(gid), os.setuid(uid)),
                                  capture_output=True, text=True)
            if proc.returncode:
                raise RuntimeError(proc.stderr or proc.stdout)
            print(proc.stdout, end='', flush=True)
            observed = Dqblk()
            quota(device, uid, 0x800007, observed)
            if observed.bhard != 8192 or observed.space == 0:
                raise ValueError('quota accounting missing')
            run(shutil.which('umount'), str(mount))
            mounted = False
            attach()
            mounted = True
            device = run(shutil.which('findmnt'), '-n', '-o', 'SOURCE', '--target', str(mount))
            observed = Dqblk()
            quota(device, uid, 0x800007, observed)
            if observed.bhard != 8192 or observed.space == 0 or not (mount / 'fill').is_file():
                raise ValueError('quota or data did not persist across remount')
            print('PASS persistent ext4 quota', observed.bhard, observed.space, flush=True)
            (mount / 'fill').unlink()
            quota(device, uid, 0x800007, observed)
            if observed.space != 0:
                raise ValueError('quota not released')
            subprocess.run([sys.executable, '-I', '-B', '-c',
                            "import os,sys; f=open(sys.argv[1],'xb'); f.write(bytes(1048576)); f.flush(); os.fsync(f.fileno()); f.close()",
                            str(mount / 'recovered')],
                           preexec_fn=lambda: (os.setgroups([]), os.setgid(gid), os.setuid(uid)),
                           check=True)
            print('PASS quota release and write recovery', flush=True)

        finally:
            if mounted:
                run(shutil.which('umount'), str(mount))


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] != '--inside':
        raise SystemExit('explicit isolated invocation required')
    inside(int(sys.argv[2]), int(sys.argv[3]))
