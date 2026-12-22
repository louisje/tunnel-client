"""Kernel namespace ownership check; no environment-derived authorization."""
import os,fcntl
from pathlib import Path
NS_GET_USERNS=0xb701
def attest():
    if os.geteuid()!=0 or Path("/proc/self/uid_map").read_text().split()==["0","0","4294967295"]:
        raise ValueError("private user namespace required")
    u=os.open("/proc/self/ns/user",os.O_RDONLY|os.O_CLOEXEC)
    try:
        m=os.open("/proc/self/ns/mnt",os.O_RDONLY|os.O_CLOEXEC)
        try:
            try:owner=fcntl.ioctl(m,NS_GET_USERNS)
            except OSError as exc:raise ValueError("mount namespace attestation denied") from exc
            try:
                a,b=os.fstat(u),os.fstat(owner)
                if (a.st_dev,a.st_ino)!=(b.st_dev,b.st_ino):
                    raise ValueError("private mount namespace required")
            finally:os.close(owner)
        finally:os.close(m)
    finally:os.close(u)
