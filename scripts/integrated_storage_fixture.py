"""Historical authority integration: capacity, FUSE, execution and generation replacement."""
import json,sys,os,hashlib,fcntl
from pathlib import Path
from storage_lifecycle import mount_owner
from toolchain_storage import StoreFuse

def exercise(scope):
    m=scope["m"];s=scope["s"];b=scope["b"];d=scope["d"]
    args=(scope["groups"],{"go":scope["g"],"ui":scope["c"]/"stage"},{"go":256*1024**2,"ui":224*1024**2},scope["origins"],json.loads(s.metadata)["directories"])
    snapshots={"reserved":b.snapshot()}
    token=m.install(s);owner=m._manager._current
    snapshots["active"]=b.snapshot()
    try:
        assert os.fstat(s._fd).st_size==s.size
        assert fcntl.fcntl(s._fd,fcntl.F_GET_SEALS)==15
        target=d/"read-mount";target.mkdir()
        try:
            with mount_owner(owner,token,target):
                for view,path in (("go","bin/go"),("ui","bin/node")):
                    file=target/view/path
                    assert hashlib.file_digest(file.open("rb"),"sha256").hexdigest()==scope["groups"][view][path]["sha256"]
                    assert file.stat().st_mode&0o100
                try:m.build_store(*args)
                except ValueError as e:assert "capacity" in str(e)
                else:raise AssertionError("overcommit")
                snapshots["capacity_rejected"]=b.snapshot()
        finally:target.rmdir()
        for kind in ("go","node","pnpm","corepack"):
            print(kind,m.execute(token,kind,trace=d/(kind+".trace")).decode().strip(),flush=True)
        owner.close();assert b.used==0
        snapshots["retired_released"]=b.snapshot()
        replacement=m.build_store(*args);new=m.install(replacement)
        assert new is not token
        try:m.execute(token,"node")
        except ValueError:pass
        else:raise AssertionError("stale generation accepted")
        assert m.execute(new,"node").decode().strip()=="v22.23.5"
        snapshots["replacement"]=b.snapshot()
    finally:m.close();m.reap()
    snapshots["released"]=b.snapshot()
    assert b.used==0 and not m._targets
    (d/"accounting.json").write_text(json.dumps(snapshots,indent=2))
    print("INTEGRATED RELEASED",flush=True)

if __name__=="__main__":
    check=Path(sys.argv[1]);sys.argv=sys.argv[1:]
    scope={}
    exec(compile(check.read_text().split("token=m.install(s)")[0],str(check),"exec"),scope)
    exercise(scope)
