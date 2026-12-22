"""Private namespace fixture supervisor; caller owns namespace isolation."""
import ctypes
import os
import signal
import time
import subprocess
import select
from fuse_seccomp import install
from contextlib import contextmanager

def mount_identity(target):
    # Exact mountpoint, in this mount namespace; reject stacked mounts.
    target=os.fsdecode(target)
    escaped=target.replace("\\","\\134").replace(" ","\\040").replace("\t","\\011").replace("\n","\\012")
    with open("/proc/self/mountinfo") as f:
        ids=[line.split()[0] for line in f if line.split()[4]==escaped]
    if len(ids)>1:raise RuntimeError("stacked mount")
    return (os.stat("/proc/self/ns/mnt").st_ino,ids[0] if ids else None)

class CleanupPending(RuntimeError):
    def __init__(self,pid,target,unmounted,identity=None):
        super().__init__("daemon or mount cleanup pending")
        self.pid=pid;self.target=target;self.unmounted=unmounted;self.identity=identity
    def reap(self):
        if not self.unmounted:
            if self.identity is None or mount_identity(self.target)!=self.identity:return False
            lib=ctypes.CDLL(None,use_errno=True)
            if lib.umount2(self.target,2):return False
            self.unmounted=True
        if self.pid is not None:
            if not os.waitpid(self.pid,os.WNOHANG)[0]:return False
            self.pid=None
        return True

@contextmanager
def mounted(snapshot, target):
    lib=ctypes.CDLL(None,use_errno=True)
    f=os.open("/dev/fuse",os.O_RDWR|os.O_CLOEXEC)
    target=os.fsencode(target)
    pid=None
    active=False
    identity=None
    ready_r=ready_w=-1
    try:
        if lib.mount(b"sealed",target,b"fuse",1,f"fd={f},rootmode=40000,user_id=0,group_id=0".encode()):
            raise OSError(ctypes.get_errno(),"mount")
        active=True
        identity=mount_identity(target)
        ready_r,ready_w=os.pipe2(os.O_CLOEXEC)
        pid=os.fork()
        if pid==0:
            try:
                if lib.prctl(4,0,0,0,0) or lib.prctl(38,1,0,0,0):raise RuntimeError("daemon prctl")
                for fd in os.listdir("/proc/self/fd"):
                    n=int(fd)
                    if n not in (f,snapshot.fd,ready_w):
                        try:os.close(n)
                        except OSError:pass
                install()
                snapshot.serve(f,ready_w)
            except BaseException:os._exit(1)
            os._exit(0)
        os.close(f);f=-1
        os.close(ready_w);ready_w=-1
        if not select.select([ready_r],[],[],2)[0] or os.read(ready_r,1)!=b'R':raise RuntimeError('daemon readiness')
        os.close(ready_r);ready_r=-1
        yield pid
        if os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT):raise RuntimeError('daemon exited before mount acceptance')
    finally:
        unmounted=not active
        pending_pid=pid
        deadline_hit=False
        try:
            if active and identity is not None and mount_identity(target)==identity:
                unmounted=not lib.umount2(target,2)
        except Exception:
            pass
        for fd in (f,ready_r,ready_w):
            if fd>=0:
                try:os.close(fd)
                except OSError:pass
        try:
            if pid:
                deadline=time.monotonic()+2
                while True:
                    if os.waitpid(pid,os.WNOHANG)[0]:
                        pending_pid=None;break
                    if time.monotonic()>=deadline:
                        deadline_hit=True
                        os.kill(pid,signal.SIGKILL)
                        deadline=time.monotonic()+1
                        while time.monotonic()<deadline:
                            if os.waitpid(pid,os.WNOHANG)[0]:
                                pending_pid=None;break
                            time.sleep(.01)
                        break
                    time.sleep(.01)
        except Exception as exc:
            raise CleanupPending(pending_pid,target,unmounted,identity) from exc
        if pending_pid is not None or not unmounted:
            raise CleanupPending(pending_pid,target,unmounted,identity)
        if deadline_hit:raise RuntimeError("daemon shutdown deadline")

def supervised_build(snapshot,target,args_factory,stdout,stderr):
    """Monitor daemon while filtered build runs; fail on early daemon exit."""
    from isolated_build import filtered_command
    with mounted(snapshot,target) as pid, filtered_command(args_factory()) as (args,fds):
        proc=subprocess.Popen(args,pass_fds=fds,stdout=stdout,stderr=stderr,start_new_session=True)
        try:
            while proc.poll() is None:
                if os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT):
                    raise RuntimeError("daemon exited during build")
                time.sleep(.05)
            if os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT):
                raise RuntimeError("daemon exited before build acceptance")
            return proc.returncode
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait(timeout=2)
