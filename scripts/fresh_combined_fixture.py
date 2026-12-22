"""Scoped combined storage execution; historical evidence pin, not release authority."""
import sys,json,hashlib,shutil,tempfile
from pathlib import Path
from unittest.mock import patch
from dependency_cache_sealing import admit
from storage_lifecycle import Manager,mount_owner
import unified_executor as ue

def main(d,p,c,g,pin):
    raw=(d.parent/"combined.json").read_bytes()
    roots={"go":g,"ui":c/"stage","go-cache":Path(Path("/tmp/tunnel-l62d4-boundary.latest").read_text().strip())/"nonempty/cache","pnpm":p/"projected/store/v11/files","metadata":d.parent/"projected","sqlite":p/"sqlite"}
    b=ue._AUTHORITY_BUDGET
    try:admit(roots,raw,"0"*64,b)
    except ValueError:pass
    else:raise AssertionError("wrong pin")
    if pin!="ad5403e65b1373b8beaf225cbba8461a63581bb97e53dc491d464291922d0d8d":raise ValueError("historical pin")
    bad=d/"corrupt-sqlite";bad.mkdir()
    (bad/"index.db").write_bytes((roots["sqlite"]/"index.db").read_bytes()+b"corrupt")
    try:admit(dict(roots,sqlite=bad),raw,pin,b)
    except ValueError as e:assert "cache integrity mismatch sqlite" in str(e)
    else:raise AssertionError("corrupt index admitted")
    assert b.used==0
    print("CORRUPTED_INDEX_REJECTED",flush=True)
    s=admit(roots,raw,pin,b);print("ACCOUNTING",b.snapshot(),flush=True);manager=Manager(b);owner=manager.replace(s);token=owner.generation
    digest=hashlib.sha256(s.metadata).hexdigest();target=d/"mount";target.mkdir()
    results={};original=ue._command
    try:
        with mount_owner(owner,token,target):
            store=d/"store/v11";store.mkdir(parents=True)
            shutil.copytree(target/"pnpm",store/"files")
            shutil.copyfile(target/"sqlite/index.db",store/"index.db")
            assert hashlib.sha256((store/"index.db").read_bytes()).hexdigest()==json.loads(raw)["sqlite"]["index.db"]["sha256"]
        for name,kind,tail,expected in [
            ("go-positive","go",["/closure/go/bin/go","mod","download","github.com/google/uuid@v1.6.0"],None),
            ("go-negative","go",["/closure/go/bin/go","mod","download","example.invalid/missing@v1.0.0"],"module lookup disabled"),
            ("pnpm-positive","node",[] ,None),
            ("pnpm-negative","node",[] ,"ERR_PNPM_NO_OFFLINE_TARBALL"),
            ("boundary","node",["/closure/ui/bin/node","-e","const f=require('fs');if(f.existsSync('/home/louis'))throw Error('host visible');for(const p of ['/closure/go-cache/x','/closure/pnpm/x','/escape']){try{f.writeFileSync(p,'x');throw Error('write allowed')}catch(e){if(e.code!=='EROFS')throw e}}console.log('BOUNDARY_OK')"],None)]:
            work=d/name;work.mkdir()
            source=p/"projected/source" if kind=="node" else roots["go-cache"].parent/"source"
            for f in source.iterdir():shutil.copyfile(f,work/f.name)
            pins={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in work.iterdir()}
            cache=d/"store" if name=="pnpm-positive" else d/"empty"
            cache.mkdir(exist_ok=True)
            if name.startswith("pnpm"):
                tail=["/closure/ui/cache/v1/pnpm/12.14.0/pnpm-native","--pm-on-fail=ignore","install","--offline","--frozen-lockfile","--ignore-scripts","--no-trust-lockfile","--store-dir","/deps","--package-import-method=copy"]
            def command(t,k,v):
                args=original(t,k,v);binary="/closure/go/bin/go" if k=="go" else "/closure/ui/bin/node"
                return args[:args.index(binary)-2]+["--bind",str(work),"/work","--bind",str(cache),"/deps","--ro-bind",str(t/"metadata"),"/tmp/.cache/pnpm","--setenv","GOPROXY","off","--setenv","GOSUMDB","off","--setenv","GOMODCACHE","/closure/go-cache","--setenv","GOCACHE","/tmp/gocache","--remount-ro","/","--chdir","/work"]+tail
            with patch.object(ue,"_command",command):
                try:out=ue._run(manager,token,digest,target,kind,"12.14.0")
                except RuntimeError as e:
                    if expected is None or expected not in str(e):raise
                    results[name]=str(e)
                else:
                    assert expected is None;results[name]=out.decode()
            assert all(hashlib.sha256((work/k).read_bytes()).hexdigest()==v for k,v in pins.items())
            print(name,results[name][:900],flush=True)
    finally:owner.close();manager.reap()
    assert b.used==0
    (d/"results.json").write_text(json.dumps(results,indent=2));print("RELEASED")
if __name__=="__main__":main(*map(Path,sys.argv[1:5]),sys.argv[5])
