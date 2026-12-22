"""Real dependency cache sealing with shared toolchain capacity."""
import sys,json,hashlib,shutil,os
from pathlib import Path
from dependency_cache_sealing import inventory,admit
from source_provenance import canonical
from pnpm_store_verify import verify_blobs
from toolchain_storage import StoreFuse
from fuse_supervisor import mounted

def exercise(scope):
    m,s,b,d=(scope[k] for k in ("m","s","b","d"))
    previous=Path("/tmp/tunnel-l62d4-pnpm.latest").read_text().strip()
    prior=Path(previous)/"retry"
    roots={"pnpm":prior/"store/v11/files","metadata":prior/"metadata","go-cache":Path(Path("/tmp/tunnel-l62d4-boundary.latest").read_text().strip())/"nonempty/cache"}
    historic=Path(Path("/tmp/tunnel-l62c-integrity.latest").read_text().strip())
    assert verify_blobs(roots["pnpm"],json.loads((historic/"store.json").read_text()))==3781
    raw=canonical({k:inventory(v) for k,v in roots.items()})
    (d/"cache-manifest.json").write_bytes(raw);pin=hashlib.sha256(raw).hexdigest()
    print("cache logical bytes",sum(e["size"] for v in json.loads(raw).values() for e in v.values()),flush=True)
    try:
        try:cache=admit(roots,raw,pin,b)
        except ValueError as e:
            if "capacity" not in str(e) and "global budget" not in str(e):raise
            print("shared capacity rejection",str(e),flush=True)
        else:cache.close();raise AssertionError("expected capacity rejection")
    finally:m.close();m.reap()
    assert b.used==0
    cache=admit(roots,raw,pin,b)
    try:
        target=d/"mount";target.mkdir()
        with mounted(StoreFuse(cache),target):
            for k,v in json.loads(raw).items():
                name=next(iter(v));p=target/k/name
                assert hashlib.sha256(p.read_bytes()).hexdigest()==v[name]["sha256"]
                try:p.write_bytes(b"bad")
                except OSError as e:assert e.errno==30
                else:raise AssertionError("write allowed")
            print("three actual FUSE views verified",flush=True)
        target.rmdir()
    finally:cache.close()
    assert b.used==0
    print("RELEASED",flush=True)
if __name__=="__main__":
    check=Path(sys.argv[1]);sys.argv=sys.argv[1:];scope={}
    exec(compile(check.read_text().split("token=m.install(s)")[0],str(check),"exec"),scope)
    exercise(scope)
