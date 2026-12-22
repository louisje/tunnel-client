"""Conservative recovery of a crashed privileged scratch generation.

Run in a fresh private mount namespace as root. A busy loop remains quarantined.
The root-owned lock inode is never replaced or removed.
"""
import errno
import fcntl
import glob
import json
import os
import re
import stat
import struct
from pathlib import Path

LOCK = "/run/tunnel-scratch-budget.lock"
GET_STATUS = 0x4C05
CLEAR_FD = 0x4C01


class RecoveryPending(RuntimeError):
    pass


def _lock():
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077 or st.st_nlink != 1:
            raise ValueError("invalid scratch lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def reserve_global(generation, uid=None):
    if not isinstance(generation, bytes) or len(generation) != 32:
        raise ValueError("invalid generation")
    fd = _lock()
    try:
        if os.fstat(fd).st_size:
            raise RecoveryPending("previous generation requires recovery")
        record = json.dumps(dict(version=1, generation=generation.hex(), uid=uid),
                            sort_keys=True, separators=(",", ":")).encode()
        if os.write(fd, record) != len(record):
            raise OSError("short journal write")
        os.fsync(fd)
        return fd
    except BaseException:
        os.close(fd)
        raise


def release_global(fd):
    # The caller must have confirmed all resources were released.
    os.ftruncate(fd, 0)
    os.fsync(fd)
    os.close(fd)


def _protected_directory(path):
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022 or path.resolve() != path:
        raise ValueError("untrusted recovery directory")


def _status(fd):
    try:
        return struct.unpack_from("=QQQQQ", fcntl.ioctl(fd, GET_STATUS, bytes(232)))
    except OSError as exc:
        if exc.errno in (errno.ENXIO, errno.ENODEV):
            return None
        raise


def _matching_loops(identity):
    found = []
    for name in sorted(glob.glob("/dev/loop[0-9]*")):
        if not re.fullmatch(r"/dev/loop[0-9]+", name):
            continue
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            st = os.fstat(fd)
            if not stat.S_ISBLK(st.st_mode) or os.major(st.st_rdev) != 7:
                raise ValueError("invalid loop device")
            info = _status(fd)
            if info and info[:2] == identity:
                if info[3] or info[4]:
                    raise ValueError("unexpected loop offset or limit")
                found.append(name)
        finally:
            os.close(fd)
    return found


def recover():
    from privileged_disk_scratch import private_root
    from scratch_supervisor import socket_path
    private_root()
    fd = _lock()
    try:
        raw = os.read(fd, 1025)
        if not raw:
            return "EMPTY"
        if len(raw) > 1024:
            raise ValueError("oversized journal")
        record = json.loads(raw)
        if set(record) != {"version", "generation", "uid"} or record["version"] != 1:
            raise ValueError("invalid journal")
        nonce = bytes.fromhex(record["generation"])
        path = socket_path(record["uid"], nonce)
        for directory in (path, path / "private"):
            _protected_directory(directory)
        base = path / "private"
        entries = list(base.iterdir())
        if len(entries) > 1:
            raise ValueError("ambiguous volume")
        for directory in entries:
            if not re.fullmatch(r"volume-[a-z0-9_]+", directory.name):
                raise ValueError("unexpected volume name")
            _protected_directory(directory)
            if set(p.name for p in directory.iterdir()) - {"scratch.img", "mount"}:
                raise ValueError("unexpected volume contents")
            root = directory / "mount"
            if root.exists():
                _protected_directory(root)
                escaped = str(root).replace("\\", "\\134").replace(" ", "\\040").replace("\t", "\\011").replace("\n", "\\012")
                for line in Path("/proc/self/mountinfo").read_text().splitlines():
                    if line.split(" - ", 1)[0].split()[4] == escaped:
                        raise RecoveryPending("mount visible in recovery namespace")
            image = directory / "scratch.img"
            if image.exists():
                image_fd = os.open(image, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                try:
                    st = os.fstat(image_fd)
                    from build_scratch_reservation import SCRATCH
                    if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                            or st.st_mode & 0o077 or not 0 <= st.st_size <= SCRATCH):
                        raise ValueError("invalid backing image")
                    identity = (st.st_dev, st.st_ino)
                    loops = _matching_loops(identity)
                    if len(loops) > 1:
                        raise ValueError("ambiguous loop ownership")
                    if loops:
                        loop = os.open(loops[0], os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
                        try:
                            info = _status(loop)
                            if info and info[:2] == identity:
                                fcntl.ioctl(loop, CLEAR_FD)
                            elif info:
                                raise ValueError("loop identity changed")
                        finally:
                            os.close(loop)
                        if _matching_loops(identity):
                            raise RecoveryPending("loop still pinned by a mount or descriptor")
                finally:
                    os.close(image_fd)
                image.unlink()
            if root.exists():
                root.rmdir()
            directory.rmdir()
        control = path / "control"
        if control.exists():
            st = control.lstat()
            if not stat.S_ISSOCK(st.st_mode) or st.st_uid != 0:
                raise ValueError("invalid control socket")
            control.unlink()
        # All backing resources are gone. Clear the journal before removing
        # empty containers so a crash cannot strand a journal with no path.
        os.ftruncate(fd, 0)
        os.fsync(fd)
        base.rmdir()
        path.rmdir()
        return "RECOVERED"
    finally:
        os.close(fd)


if __name__ == "__main__":
    print(recover(), flush=True)
