"""Real build mount audit, independent of historical/dependency modes."""
import subprocess
import sys
from pathlib import Path
from workspace_accounting import HardWorkspace, Budget
from unified_executor import bounded_mounts

def main(d):
    budget = Budget(600 * 1048576)
    w = HardWorkspace(d/"build-work", budget, 1048576)
    other = HardWorkspace(d/"other-work", budget, 1048576)
    high = HardWorkspace(d/"high-work", budget, 1048576, inodes=131072)
    edge = HardWorkspace(d/"edge-work", budget, 256*1048576)
    oversized = HardWorkspace(d/"oversized-work", budget, 257*1048576)
    try:
        for name in ("src", "go", "modules"):
            (d/name).mkdir(exist_ok=True)
        base = bounded_mounts(["/usr/bin/bwrap","--unshare-all","--cap-drop","ALL","--proc","/proc","--dev","/dev","--tmpfs","/tmp"], w.root)
        mounts = [["--ro-bind",str(d/n),"/"+n] for n in ("src","go","modules")]
        launcher = ["--ro-bind",str(d/"audit"),"/audit-launcher"]
        # Target resides on a required read-only input mount.
        (d/"go"/"ok").write_bytes((d/"ok").read_bytes())
        (d/"go"/"ok").chmod(0o755)
        work = ["--bind",str(w.root),"/work"]
        cases = [("build",mounts,work,[],0)]
        for i,n in enumerate(("src","go","modules")):
            cases.append(("missing-"+n,[m for j,m in enumerate(mounts) if i!=j],work,[],125))
            changed = [m[:] for m in mounts]
            changed[i][0]="--bind"
            cases.append(("writable-"+n,changed,work,[],125))
        cases += [
            ("missing-work",mounts,[],[],125),
            ("separate-work",mounts,["--bind",str(other.root),"/work"],[],125),
            ("deps",mounts,work,["--bind",str(w.root),"/deps"],125),
            ("extra-ro",mounts,work,["--ro-bind",str(d/"ok"),"/extra"],125),
            ("extra-rw",mounts,work,["--bind",str(w.root),"/extra"],125),
            ("high-inodes",mounts,["--bind",str(high.root),"/work"],["--bind",str(high.root),"/tmp"],125),
        ]
        cases += [
            ("duplicate-src",mounts,work,mounts[0],125),
            ("duplicate-work",mounts,work,work,125),
            ("wrong-device",mounts,work,["--dev-bind","/dev/zero","/dev/null"],125),
            ("extra-device",mounts,work,["--dev-bind","/dev/null","/dev/extra"],125),
        ]
        for name,inputs,workspace,extra,expected in cases:
            args=base+launcher+sum(inputs,[])+workspace+extra+["--remount-ro","/","/audit-launcher","build","/go/ok"]
            r=subprocess.run(args)
            assert r.returncode==expected,(name,r.returncode,expected)
            print(name,"PASS",flush=True)
        for name,root,expected in [("capacity-edge",edge.root,0),("capacity-over",oversized.root,125)]:
            b=bounded_mounts(["/usr/bin/bwrap","--unshare-all","--cap-drop","ALL","--proc","/proc","--dev","/dev","--tmpfs","/tmp"],root)
            r=subprocess.run(b+launcher+sum(mounts,[])+["--bind",str(root),"/work","--remount-ro","/","/audit-launcher","build","/go/ok"])
            assert r.returncode==expected,(name,r.returncode,expected)
            print(name,"PASS",flush=True)
        # Bubblewrap enforces nodev/nosuid itself. Exercise the auditor
        # independently using a real private chroot mount namespace.
        for name,flags,expected in [("flags-control","nodev,nosuid,noexec",0),("missing-nodev","dev,nosuid,noexec",125),("missing-nosuid","nodev,suid,noexec",125),("missing-noexec","nodev,nosuid,exec",125)]:
            r=subprocess.run(["unshare","-mpf","--propagation","private","sh",str(Path(__file__).with_name("build_mount_flags_fixture.sh")),str(d),name,flags,str(expected)])
            assert r.returncode==0,(name,r.returncode)
            print(name,"PASS",flush=True)
    finally:
        oversized.close()
        edge.close()
        high.close()
        other.close()
        w.close()

if __name__=="__main__":
    main(Path(sys.argv[1]))
