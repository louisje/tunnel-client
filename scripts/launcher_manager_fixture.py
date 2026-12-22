import os,sys,hashlib
from pathlib import Path
from trusted_launcher import seal
from dependency_fault_fixture import setup
import unified_executor as ue
d,p,c,g=map(Path,sys.argv[1:])
data=(d/"audit").read_bytes();digest=hashlib.sha256(data).hexdigest();fd=seal(data,digest)
try:m,roots,go,pnpm=setup(d,p,c,g,fd,digest)
finally:os.close(fd)
try:
    token=m.install_dependency(p/"combined.json",roots)
    for kind,source in (("go",go),("pnpm",pnpm)):
        print(kind,m.execute_dependency(token,kind,source),flush=True)
        assert ue._WORKSPACE_BUDGET.used==0
    m.retire_dependency()
    assert ue._AUTHORITY_BUDGET.used==0
finally:m.close()
print("MANAGER RELEASED",flush=True)
