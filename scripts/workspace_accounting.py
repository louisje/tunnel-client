"""Cooperative workspace reservation, separate from sealed memory capacity."""
from pathlib import Path
import stat
from toolchain_storage import Budget
class Workspace:
    def __init__(self,root,budget,limit):
        self.root=Path(root);self.lease=budget.reserve(limit);self.limit=limit
        try:self.root.mkdir(mode=0o700)
        except BaseException:self.lease.close();raise
    def audit(self):
        total=0
        for p in self.root.rglob("*"):
            s=p.lstat()
            if stat.S_ISREG(s.st_mode):total+=s.st_size
            elif not (stat.S_ISDIR(s.st_mode) or stat.S_ISLNK(s.st_mode)):raise ValueError("workspace entry")
        if total>self.limit:raise ValueError("workspace capacity")
        return total
    def close(self):
        import shutil
        try:shutil.rmtree(self.root)
        except FileNotFoundError:
            if self.root.exists():raise
        self.lease.close()

class HardWorkspace(Workspace):
    """Private namespace tmpfs; reservation survives failed unmount."""
    def __init__(self,root,budget,limit,*,inodes=65536):
        import subprocess,os
        # Require a non-initial user namespace and no shared mount propagation.
        from namespace_admission import attest
        attest()
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            if any(x.startswith(("shared:","master:")) for x in line.split(" - ",1)[0].split()[6:]):
                raise ValueError("private mount propagation required")
        if type(inodes) is not int or inodes<16:raise ValueError("inode limit")
        super().__init__(root,budget,limit)
        self.mounted=False
        try:
            subprocess.run(["mount","-t","tmpfs","-o",f"size={limit},nr_inodes={inodes},nodev,nosuid,noexec","tmpfs",str(self.root)],check=True)
            self.mounted=True
        except BaseException:
            super().close()
            raise
    def close(self):
        import subprocess
        if self.mounted:
            subprocess.run(["umount",str(self.root)],check=True)
            self.mounted=False
        super().close()
