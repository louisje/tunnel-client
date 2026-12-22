"""Real dependency launch with deterministic host-side process fault injection."""
import sys,os,signal,threading,hashlib,time,select
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import unified_executor as ue
from executor_authority import dependency_policy
from source_provenance import canonical

def stop_native(proc,expected):
    deadline=time.monotonic()+3
    while time.monotonic()<deadline:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():continue
            fd=None
            stopped=False
            try:
                before=(entry/"stat").read_text().rsplit(")",1)[1].split()
                if int(before[3])!=proc.pid or Path(os.readlink(entry/"exe")).name!=expected:continue
                fd=os.pidfd_open(int(entry.name))
                after=(entry/"stat").read_text().rsplit(")",1)[1].split()
                if before[19]!=after[19] or int(after[3])!=proc.pid:continue
                signal.pidfd_send_signal(fd,signal.SIGSTOP)
                stopped=True
                while time.monotonic()<deadline:
                    state=(entry/"stat").read_text().rsplit(")",1)[1].split()
                    if state[19]!=before[19]:break
                    if state[0] in ("T","t") and Path(os.readlink(entry/"exe")).name==expected:
                        print(expected,"ACTIVE_STOPPED",entry.name,flush=True)
                        return
                    time.sleep(.001)
            except (OSError,ValueError,IndexError):pass
            finally:
                if fd is not None:
                    # Successful barrier stays stopped until executor kills the group.
                    os.close(fd)
        time.sleep(.001)
    raise RuntimeError("native stop barrier not reached")

def setup(d,p,c,g,launcher_fd=None,launcher_digest=None):
    old=Path(Path("/tmp/tunnel-l62d4-capacity.latest").read_text().strip())
    go=Path(Path("/tmp/tunnel-l62d4-boundary.latest").read_text().strip())/"nonempty/cache"
    roots={"go":g,"ui":c/"stage","go-cache":go,"pnpm":old/"projected/store/v11/files","metadata":p/"projected","sqlite":old/"sqlite"}
    policy_data=dict(schemaVersion=1,**dependency_policy())
    if launcher_digest is not None:policy_data["launcher_sha256"]=launcher_digest
    raw=canonical(policy_data);policy=d/"authority.json";policy.write_bytes(raw);policy.chmod(0o444)
    m=ue.ExecutorManager.from_authority(d,policy,hashlib.sha256(raw).hexdigest(),launcher_fd=launcher_fd)
    return m,roots,go.parent/"source",old/"projected/source"

def main(d,p,c,g):
    m,roots,go_source,pnpm_source=setup(d,p,c,g)
    real=ue.subprocess.Popen
    real_mount=ue.mount_owner
    daemon=[]
    @contextmanager
    def mount(*args):
        with real_mount(*args) as pid:
            daemon[:]=[pid];yield pid
    for kind,source in [("go",go_source),("pnpm",pnpm_source)]:
        for fault in ("crash",):
            token=m.install_dependency(p/"combined.json",roots);event=threading.Event();seen=[]
            def launch(args,*a,**kw):
                proc=real(args,*a,**kw)
                if args[0]=="/usr/bin/bwrap":
                    seen.append(proc)
                    try:
                        stop_native(proc, "go" if kind=="go" else "pnpm-native")
                    except BaseException:
                        if proc.returncode is None:
                            os.killpg(proc.pid,signal.SIGKILL)
                            proc.wait()
                        raise
                    os.kill(daemon[0],signal.SIGKILL)
                    while not os.waitid(os.P_PID,daemon[0],os.WEXITED|os.WNOHANG|os.WNOWAIT):time.sleep(.001)
                    if fault=="cleanup":
                        wait=proc.wait
                        def fail(*a,**kw):raise OSError("injected wait failure")
                        proc.wait=fail
                        proc.saved_wait=wait
                return proc
            try:
                with patch.object(ue,"mount_owner",mount),patch.object(ue.subprocess,"Popen",launch):
                    try:m.execute_dependency(token,kind,source,cancel=event)
                    except RuntimeError as e:assert "daemon exited" in str(e)
                    else:raise AssertionError("cancellation accepted")
                assert len(seen)==1
                if fault=="cleanup":
                    assert m._dependency_owner.state=="QUARANTINED"
                    assert m._dependency_targets and m._dependency_targets[0][1].exists()
                    assert ue._AUTHORITY_BUDGET.used==475074376
                    seen[0].wait=seen[0].saved_wait;seen[0].wait()
                m.retire_dependency()
                for _ in range(100):
                    m.reap()
                    if ue._AUTHORITY_BUDGET.used==0:break
                    __import__("time").sleep(.02)
                assert ue._AUTHORITY_BUDGET.used==0
                assert not m._dependency_targets
                print(kind,fault,"RELEASED",flush=True)
            finally:
                if seen and hasattr(seen[0],"saved_wait"):seen[0].wait=seen[0].saved_wait
    m.close()
if __name__=="__main__":main(*map(Path,sys.argv[1:]))
