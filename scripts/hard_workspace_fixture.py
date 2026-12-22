"""Real tmpfs ENOSPC and retryable unmount failure in a private namespace."""
import errno,sys,subprocess
from pathlib import Path
from unittest.mock import patch
from workspace_accounting import HardWorkspace,Budget
def main(root):
    b=Budget(1048576)
    w=HardWorkspace(root/"workspace",b,1048576)
    try:
        try:
            with (w.root/"large").open("wb",buffering=0) as f:
                for _ in range(32):f.write(b"x"*65536)
        except OSError as e:assert e.errno==errno.ENOSPC
        else:raise AssertionError("hard limit not enforced")
        print("ENOSPC PASS",flush=True)
        real=subprocess.run
        def fail(args,*a,**kw):
            if args[0]=="umount":raise subprocess.CalledProcessError(1,args)
            return real(args,*a,**kw)
        with patch("subprocess.run",fail):
            try:w.close()
            except subprocess.CalledProcessError:pass
            else:raise AssertionError("cleanup failure lost")
        assert w.mounted and b.used==1048576 and w.root.exists()
        print("CLEANUP RETAINED",flush=True)
    finally:w.close()
    assert b.used==0 and not w.root.exists()
    print("RELEASED",flush=True)
if __name__=="__main__":main(Path(sys.argv[1]))
