"""Scoped native AArch64 build filter, not a general syscall allowlist."""
import ctypes as C
import errno
import os
import platform

class Compare(C.Structure):
    _fields_=[("arg",C.c_uint),("op",C.c_int),("a",C.c_uint64),("b",C.c_uint64)]

DENY=("unshare","setns","mount","umount2","pivot_root","open_tree","move_mount","fsopen","fsconfig","fsmount","fspick","mount_setattr","chroot")
NS_FLAGS=(0x80,0x20000,0x02000000,0x04000000,0x08000000,0x10000000,0x20000000,0x40000000)

def export(fd):
    if platform.machine()!="aarch64":raise ValueError("native AArch64 required")
    lib=C.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes=[C.c_uint32];lib.seccomp_init.restype=C.c_void_p
    lib.seccomp_release.argtypes=[C.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes=[C.c_char_p];lib.seccomp_syscall_resolve_name.restype=C.c_int
    lib.seccomp_rule_add_array.argtypes=[C.c_void_p,C.c_uint32,C.c_int,C.c_uint,C.POINTER(Compare)]
    lib.seccomp_export_bpf.argtypes=[C.c_void_p,C.c_int]
    ctx=lib.seccomp_init(0x7fff0000)
    if not ctx:raise RuntimeError("seccomp init")
    def rule(name,err,cmp=None):
        nr=lib.seccomp_syscall_resolve_name(name.encode())
        if nr<0:raise RuntimeError("unknown syscall "+name)
        rc=lib.seccomp_rule_add_array(ctx,0x50000|err,nr,int(cmp is not None),C.byref(cmp) if cmp is not None else None)
        if rc:raise RuntimeError("seccomp rule "+name+": "+str(rc))
    try:
        for name in DENY:rule(name,errno.EPERM)
        rule("clone3",errno.ENOSYS)
        for flag in NS_FLAGS:rule("clone",errno.EPERM,Compare(0,7,flag,flag))
        if lib.seccomp_export_bpf(ctx,fd):raise RuntimeError("seccomp export")
    finally:lib.seccomp_release(ctx)
