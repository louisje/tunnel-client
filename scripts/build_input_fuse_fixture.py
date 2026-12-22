"""Actual StoreFuse generation replacement and shutdown fixture."""
from build_input_admission_test import AdmissionTest
from pathlib import Path
import os
from isolated_build import admitted_command
from fuse_supervisor import mount_identity

def main():
    t=AdmissionTest();t.setUp()
    try:
        a,raw=t.admission()
        g=a.install(t.roots,raw,origins=t.origins)
        base=Path(t.t.name);target=base/"mount";target.mkdir()
        work=base/"work";work.mkdir()
        old=a._manager._current
        with admitted_command(a,g,target,work) as (args,pid):
            assert mount_identity(target)[1] is not None
            assert all(str(target/k) in args for k in t.roots)
            new=a.install(t.roots,raw,origins=t.origins)
            assert new is not g and old.state=="CLOSING"
            for k,p in (("src","go.mod"),("go","bin/go"),("modules","cache")):
                original=(t.roots[k]/p).read_bytes()
                replacement=t.roots[k]/(p+".replacement")
                replacement.write_bytes(b"replaced");os.replace(replacement,t.roots[k]/p)
                assert (target/k/p).read_bytes()==original
            assert (target/"go/bin/go").stat().st_mode&0o100
            a.close()
            assert t.b.used>0
            print("three sealed views, replacement, shutdown PASS",flush=True)
        a.reap()
        assert old.state=="CLOSED" and t.b.used==0
        assert mount_identity(target)[1] is None
        print("mount and lease release PASS",flush=True)
    finally:
        t.doCleanups()
if __name__=="__main__":main()
