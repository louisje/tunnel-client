import os,sys,hashlib,threading,time,signal,select
from pathlib import Path
from unittest.mock import patch
from contextlib import contextmanager
from trusted_launcher import seal
from dependency_fault_fixture import setup
import unified_executor as ue
d,p,c,g=map(Path,sys.argv[1:5])
fault=sys.argv[5] if len(sys.argv)>5 else "cancel"
assert fault in ("cancel","crash","cleanup")
data=(d/"audit").read_bytes();digest=hashlib.sha256(data).hexdigest();fd=seal(data,digest)
try:m,roots,go,pnpm=setup(d,p,c,g,fd,digest)
finally:os.close(fd)
real=ue.subprocess.Popen
real_mount=ue.mount_owner
daemon=[]
@contextmanager
def mount(*args):
 with real_mount(*args) as pid:
  daemon[:]=[pid];yield pid
try:
 for kind,source,target in (("go",go,"/closure/go/bin/go"),("pnpm",pnpm,"/closure/ui/cache/v1/pnpm/12.14.0/pnpm-native")):
  token=m.install_dependency(p/"combined.json",roots);event=threading.Event();ready=d/(kind+"-"+fault+".ready");handles=[];seen=[]
  def launch(args,*a,**kw):
   if args[0]!="/usr/bin/bwrap":return real(args,*a,**kw)
   proc=real([str(d/"tracer"),target,str(ready),*args],*a,**kw)
   seen.append(proc)
   try:
    deadline=time.monotonic()+3
    while not ready.exists():
     if proc.poll() is not None or time.monotonic()>deadline:raise RuntimeError("exec barrier not reached")
     time.sleep(.001)
    pid,exe=ready.read_text().strip().split(" ",1);pid=int(pid)
    assert exe==target and os.readlink(f"/proc/{pid}/exe")==target
    statpath=Path(f"/proc/{pid}/stat")
    before=statpath.read_text().rsplit(")",1)[1].split()
    handle=os.pidfd_open(pid);handles.append(handle)
    expected=roots["go"]/"bin/go" if kind=="go" else roots["ui"]/"cache/v1/pnpm/12.14.0/pnpm-native"
    actual=hashlib.sha256(Path(f"/proc/{pid}/exe").read_bytes()).hexdigest()
    assert actual==hashlib.sha256(expected.read_bytes()).hexdigest()
    after=statpath.read_text().rsplit(")",1)[1].split()
    assert before[19]==after[19] and after[0]=="t"
    poll=select.poll();poll.register(handle,select.POLLIN);assert not poll.poll(0)
    print("EXEC SHA256",actual,flush=True)
    print(kind,"PTRACE_EVENT_EXEC",pid,exe,flush=True)
    if fault=="crash":
     os.kill(daemon[0],signal.SIGKILL)
     while not os.waitid(os.P_PID,daemon[0],os.WEXITED|os.WNOHANG|os.WNOWAIT):time.sleep(.001)
    else:event.set()
    if fault=="cleanup":
     proc.saved_wait=proc.wait
     def fail(*a,**kw):raise OSError("injected wait failure")
     proc.wait=fail
    return proc
   except BaseException:
    if proc.poll() is None:os.killpg(proc.pid,signal.SIGKILL)
    proc.wait();raise
  try:
   with patch.object(ue.subprocess,"Popen",launch),patch.object(ue,"mount_owner",mount):
    try:m.execute_dependency(token,kind,source,cancel=event)
    except RuntimeError as e:assert ("daemon exited" if fault=="crash" else "executor cancelled") in str(e),str(e)
    else:raise AssertionError("cancel accepted")
   if fault=="cleanup":
    assert m._dependency_owner.state=="QUARANTINED"
    assert ue._AUTHORITY_BUDGET.used==475074376 and ue._WORKSPACE_BUDGET.used>0
    seen[0].wait=seen[0].saved_wait;seen[0].wait()
   m.retire_dependency()
   for _ in range(100):
    m.reap()
    if ue._AUTHORITY_BUDGET.used==0 and ue._WORKSPACE_BUDGET.used==0:break
    time.sleep(.02)
   assert ue._AUTHORITY_BUDGET.used==ue._WORKSPACE_BUDGET.used==0
   for h in handles:
    poll=select.poll();poll.register(h,select.POLLIN);assert poll.poll(1000)
   print(kind,fault,"RELEASED",flush=True)
  finally:
   for h in handles:os.close(h)
finally:m.close()
