"""Native daemon syscall allowlist after mount and snapshot initialization."""
import ctypes as C
import errno
import platform

ALLOW=("read","write","pread64","close","exit","exit_group","rt_sigreturn",
       "brk","mmap","munmap","mremap","mprotect","madvise","futex",
       "clock_gettime","getpid","gettid","rt_sigprocmask","rt_sigaction")

def install():
    if platform.machine()!="aarch64":raise ValueError("native AArch64 required")
    lib=C.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes=[C.c_uint32];lib.seccomp_init.restype=C.c_void_p
    lib.seccomp_release.argtypes=[C.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes=[C.c_char_p]
    lib.seccomp_rule_add_array.argtypes=[C.c_void_p,C.c_uint32,C.c_int,C.c_uint,C.c_void_p]
    lib.seccomp_load.argtypes=[C.c_void_p]
    ctx=lib.seccomp_init(0x50000|errno.EPERM)
    if not ctx:raise RuntimeError("daemon seccomp init")
    try:
        for name in ALLOW:
            nr=lib.seccomp_syscall_resolve_name(name.encode())
            if nr<0 or lib.seccomp_rule_add_array(ctx,0x7fff0000,nr,0,None):
                raise RuntimeError("daemon syscall "+name)
        if lib.seccomp_load(ctx):raise RuntimeError("daemon seccomp load")
    finally:lib.seccomp_release(ctx)
