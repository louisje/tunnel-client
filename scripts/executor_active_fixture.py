"""Actual private namespace process/daemon faults; test-only launch barrier."""
import hashlib,os,signal,subprocess,tempfile,threading,time,select,json
from pathlib import Path
from unittest.mock import patch
from toolchain_storage import SealedStore,Budget
from unified_executor import ExecutorManager,ProcessPending
import unified_executor as ue
from contextlib import contextmanager

def exercise(root,mode):
    root.mkdir()
    stage=Path(os.environ["FIXTURE_UI_STAGE"])
    manifest=json.loads((stage.parent/"final-inputs.json").read_bytes())
    selected={k:dict(e,size=(stage/k).stat().st_size) for k,e in manifest.items() if k=="bin/node" or k.startswith("lib/") or k=="project/package.json"}
    import shutil
    subset=root/"subset"
    for k in selected:
        dst=subset/k;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(stage/k,dst)
    stage=subset
    groups={"ui":selected}
    budget=Budget(160*1024**2);store=SealedStore(groups,{"ui":stage},{"ui":160*1024**2},budget,{"ui":b"scoped fixture"})
    snapshots={"reserved":budget.snapshot()}
    if os.environ.get("FIXTURE_AUTHORITY_CHECK"):
        store.close()
        import sys
        check=Path(os.environ["FIXTURE_AUTHORITY_CHECK"])
        source=check.read_text().split("token=m.install(s)")[0]
        old=sys.argv
        try:
            sys.argv=[str(check),str(root),os.environ["FIXTURE_GO_EVIDENCE"],os.environ["FIXTURE_UI_EVIDENCE"],os.environ["FIXTURE_GOROOT"]]
            scope={}
            exec(compile(source,str(check),"exec"),scope)
        finally:sys.argv=old
        manager=scope["m"];store=scope["s"];budget=scope["b"]
        snapshots={"reserved":budget.snapshot()}
        token=manager.install(store)
    else:
        manager=object.__new__(ExecutorManager)
        manager._configure(root,hashlib.sha256(store.metadata).hexdigest(),"go1.27.5","22.23.5","22.23.5","12.14.0",telemetry_sha256=hashlib.sha256(b"off").hexdigest())
        token=manager._manager.replace(store).generation
    cancel=threading.Event();real_mount=ue.mount_owner;real_popen=subprocess.Popen
    snapshots["active"]=budget.snapshot()
    entered=root/"entered";procs=[]
    @contextmanager
    def mount(*args):
        with real_mount(*args) as pid:
            daemon.append(pid);yield pid
    daemon=[]
    def launch(args,**kw):
        proc=real_popen(args,**kw)
        procs.append(proc)
        if not select.select([proc.stdout],[],[],3)[0]:raise RuntimeError("barrier timeout")
        marker=proc.stdout.readline()
        if marker!=b"ACTIVE\n":raise RuntimeError("barrier failed: "+repr(marker))
        print(mode,"SEALED_NODE_ACTIVE",flush=True)
        if mode=="crash":
            os.kill(daemon[0],signal.SIGKILL)
            deadline=time.monotonic()+3
            while not os.waitid(os.P_PID,daemon[0],os.WEXITED|os.WNOHANG|os.WNOWAIT):
                if time.monotonic()>deadline:raise RuntimeError("daemon exit barrier timeout")
                time.sleep(.01)
        else:cancel.set()
        if mode=="cleanup":
            original=proc.wait
            def fail(*a,**k):raise subprocess.TimeoutExpired("fixture",2)
            proc.wait=fail;restore.append((proc,original))
        return proc
    restore=[]
    real_command=ue._command
    def command(target,kind,version):
        return real_command(target,"node",version)[:-1]+["-e","process.stdout.write('ACTIVE\\n');setInterval(()=>{},1000)"]
    try:
        with patch.object(ue,"mount_owner",mount),patch.object(ue,"_command",side_effect=command),patch.object(ue,"subprocess",ue.subprocess),patch.object(ue.subprocess,"Popen",side_effect=launch):
            try:manager.execute(token,"node",cancel)
            except RuntimeError as exc:
                print(mode,type(exc).__name__,str(exc),flush=True)
                if mode=="cleanup":assert "cancelled" in str(exc) and isinstance(exc.__cause__,ProcessPending)
                else:assert ("cancelled" if mode=="cancel" else "daemon exited") in str(exc)
            else:raise AssertionError("fault accepted")
        if os.environ.get("FIXTURE_INTEGRATED_RECOVERY"):
            args=(scope["groups"],{"go":scope["g"],"ui":scope["c"]/"stage"},{"go":256*1024**2,"ui":224*1024**2},scope["origins"],json.loads(store.metadata)["directories"])
            assert budget.used==store.size
            try:manager.build_store(*args)
            except ValueError as exc:assert "capacity" in str(exc)
            else:raise AssertionError("overcommit after fault")
            snapshots["fault_capacity_rejected"]=budget.snapshot()
        if mode=="cleanup":
            snapshots["quarantined"]=budget.snapshot()
            assert snapshots["quarantined"]["states"]["QUARANTINED"]==store.size
            assert budget.used>0 and manager._targets
            for proc,original in restore:proc.wait=original;original(timeout=2)
            manager.reap();assert not manager._targets
        if os.environ.get("FIXTURE_INTEGRATED_RECOVERY"):
            manager._manager._current.close()
            manager.reap();assert budget.used==0
            snapshots["old_released"]=budget.snapshot()
            replacement=manager.build_store(*args);new=manager.install(replacement)
            assert new is not token
            try:manager.execute(token,"node")
            except ValueError:pass
            else:raise AssertionError("stale generation accepted")
            assert manager.execute(new,"node").decode().strip()=="v22.23.5"
            snapshots["replacement"]=budget.snapshot()
        manager.close();assert budget.used==0
        snapshots["released"]=budget.snapshot()
        (root/"accounting.json").write_text(json.dumps(snapshots,indent=2))
        assert all(p.poll() is not None for p in procs)
        print(mode,"RELEASED",flush=True)
    finally:
        for proc,original in restore:proc.wait=original
        for proc in procs:
            if proc.poll() is None:proc.kill();proc.wait(timeout=2)
        manager.close()
def containment(root):
    """Real process group fixtures; descendant exits cooperatively, never signal a reaped leader."""
    import sys
    from storage_lifecycle import Owner
    class Store:
        closed=False
        def close(self):self.closed=True
    root.mkdir()
    for remaining in (False,True):
        store=Store();owner=Owner(store,object())
        daemon=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"])
        child=None
        try:
            with owner.borrow(owner.generation):
                code="pass"
                if remaining:
                    code="import os,time; p=os.fork(); os._exit(0) if p else (os.close(1),os.close(2),time.sleep(1.5))"
                    try:ue._invoke(owner,owner.generation,daemon.pid,[sys.executable,"-c",code],(),None,None)
                    except ProcessPending:pass
                    else:raise AssertionError("remaining group accepted")
                    assert owner.state=="QUARANTINED" and not store.closed
                    deadline=time.monotonic()+4
                    while owner.state=="QUARANTINED" and time.monotonic()<deadline:
                        owner.reap();time.sleep(.05)
                    assert owner.state!="QUARANTINED"
                else:
                    assert ue._invoke(owner,owner.generation,daemon.pid,[sys.executable,"-c",code],(),None,None)==b""
            owner.close();assert store.closed
            print("remaining-descendant actual" if remaining else "leader-exit actual", "RELEASED",flush=True)
        finally:
            daemon.terminate();daemon.wait(timeout=2)

if __name__=="__main__":
    import sys
    for mode in ("cancel","crash","cleanup"):exercise(Path(sys.argv[1])/mode,mode)
    containment(Path(sys.argv[1])/"containment")
