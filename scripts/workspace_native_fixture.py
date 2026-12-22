"""Real dependency execution with bounded workspace and actual kernel faults."""
import os,sys,errno,subprocess
from pathlib import Path
from dependency_fault_fixture import setup
from workspace_accounting import HardWorkspace,Budget
import unified_executor as ue
def main(d,p,c,g):
    b=Budget(1048576)
    w=HardWorkspace(d/"kernel",b,1048576,inodes=32)
    try:
        fd=os.open(w.root,os.O_RDONLY|os.O_DIRECTORY)
        try:
            try:w.close()
            except subprocess.CalledProcessError:pass
            else:raise AssertionError("busy unmount accepted")
            assert w.mounted and b.used==1048576
            print("EBUSY RETAINED",flush=True)
        finally:os.close(fd)
        try:
            for i in range(64):(w.root/str(i)).touch()
        except OSError as e:assert e.errno==errno.ENOSPC
        else:raise AssertionError("inode exhaustion not enforced")
        print("INODE ENOSPC",flush=True)
    finally:w.close()
    assert b.used==0
    m,roots,go,pnpm=setup(d,p,c,g)
    try:
        for kind,source in (("go",go),("pnpm",pnpm)):
            token=m.install_dependency(p/"combined.json",roots)
            out=m.execute_dependency(token,kind,source)
            assert ue._WORKSPACE_BUDGET.used==0 and not m._workspace_reservations
            m.retire_dependency()
            assert ue._AUTHORITY_BUDGET.used==0
            print(kind,"HARD WORKSPACE PASS",flush=True)
    finally:m.close()
if __name__=="__main__":main(*map(Path,sys.argv[1:]))
