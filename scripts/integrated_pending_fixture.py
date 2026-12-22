"""Authority-backed combined storage; injected real host descendant at launch boundary."""
import sys,os,time,json,signal,subprocess
from pathlib import Path
from unittest.mock import patch
import unified_executor as ue
from dependency_fault_fixture import setup

def reject(fn,reason):
    try:fn()
    except ValueError as e:assert reason in str(e),str(e)
    else:raise AssertionError("unexpected admission")

def main(d,p,c,g,scenario_only=None):
    m,roots,source,_=setup(d,p,c,g)
    manifest=p/"combined.json"
    budget=ue._AUTHORITY_BUDGET
    real=subprocess.Popen
    snapshots={}
    gate=d/"release"
    ready=d/"ready"
    # Real descendant, deliberately outside bwrap: tests host process-group
    # containment, not hostile sandbox escape.
    code="""import os,sys,time
if os.fork():os._exit(0)
os.close(1);os.close(2)
open(sys.argv[1],'w').write(str(os.getpid()))
while not os.path.exists(sys.argv[2]):time.sleep(.01)
"""
    for scenario in ((str(scenario_only),) if scenario_only else ("descendant","cross-generation","shutdown")):
        gate.unlink(missing_ok=True);ready.unlink(missing_ok=True)
        token=m.install_dependency(manifest,roots)
        owner=m._dependency_owner
        def launch(args,*a,**kw):
            if args[0]=="/usr/bin/bwrap":
                proc=real([sys.executable,"-c",code,str(ready),str(gate)],stdout=kw["stdout"],stderr=kw["stderr"],start_new_session=True)
                deadline=time.monotonic()+2
                while not ready.exists() and time.monotonic()<deadline:time.sleep(.01)
                assert ready.exists()
                return proc
            return real(args,*a,**kw)
        try:
            with patch.object(ue.subprocess,"Popen",launch):
                try:m.execute_dependency(token,"go",source)
                except ue.ProcessPending:pass
                else:raise AssertionError("descendant not quarantined")
            assert owner.state=="QUARANTINED" and budget.used==475074376
            assert len(m._dependency_targets)==1
            original,workspace=m._dependency_targets[0]
            assert original is owner and workspace.is_dir()
            assert ue._WORKSPACE_BUDGET.used==ue._WORKSPACE_LIMIT
            assert m._workspace_reservations[workspace].mounted
            snapshots[scenario+"-pending"]=budget.snapshot()
            if scenario=="shutdown":
                m.close()
                reject(lambda:m.install_dependency(manifest,roots),"authority")
            else:
                reject(lambda:m.install_dependency(manifest,roots),"capacity")
            m.reap()
            assert workspace.exists() and budget.used==475074376
            assert ue._WORKSPACE_BUDGET.used==ue._WORKSPACE_LIMIT
            gate.touch()
            deadline=time.monotonic()+4
            while budget.used and time.monotonic()<deadline:
                m.reap();time.sleep(.02)
            assert budget.used==0 and owner.state=="CLOSED" and not workspace.exists()
            assert ue._WORKSPACE_BUDGET.used==0 and not m._workspace_reservations
            snapshots[scenario+"-released"]=budget.snapshot()
            if scenario=="cross-generation":
                new=m.install_dependency(manifest,roots)
                assert new is not token
                reject(lambda:m.execute_dependency(token,"go",source),"admission")
                m.execute_dependency(new,"go",source)
                m.retire_dependency()
                assert budget.used==0 and ue._WORKSPACE_BUDGET.used==0
            print(scenario,"PASS",flush=True)
        finally:
            gate.touch();m.reap()
    m.close()
    (d/"pending-accounting.json").write_text(json.dumps(snapshots,indent=2))
if __name__=="__main__":main(*map(Path,sys.argv[1:]))
