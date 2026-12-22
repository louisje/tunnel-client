"""Audit real sandbox mountinfo through a bounded synthetic probe."""
import subprocess,sys
from pathlib import Path
from workspace_accounting import HardWorkspace,Budget
from unified_executor import bounded_mounts
def main(d):
    b=Budget(1048576);w=HardWorkspace(d/"workspace",b,1048576)
    try:
        args=["/usr/bin/bwrap","--unshare-all","--die-with-parent","--cap-drop","ALL","--ro-bind","/usr","/usr","--ro-bind","/lib","/lib","--proc","/proc","--dev","/dev","--tmpfs","/tmp"]
        args=bounded_mounts(args,w.root)+["--remount-ro","/","/usr/bin/cat","/proc/self/mountinfo"]
        raw=subprocess.check_output(args,text=True)
        print(raw,flush=True)
        mounts={line.split()[4]:line.split()[5].split(",") for line in raw.splitlines()}
        assert "ro" in mounts["/"] and "ro" in mounts["/proc"]
        assert "rw" in mounts["/tmp"]
        assert not any(k.startswith("/dev/") and k not in ("/dev/null","/dev/zero","/dev/random","/dev/urandom") for k in mounts)
        print("MOUNT AUDIT PASS",flush=True)
    finally:w.close()
    assert b.used==0
if __name__=="__main__":main(Path(sys.argv[1]))
