import sys
from pathlib import Path
from dependency_executor import DependencyExecutor,PIN,_AUTHORITY_BUDGET
def main(d,p,c,g):
    old=Path(Path("/tmp/tunnel-l62d4-capacity.latest").read_text().strip())
    go=Path(Path("/tmp/tunnel-l62d4-boundary.latest").read_text().strip())/"nonempty/cache"
    roots={"go":g,"ui":c/"stage","go-cache":go,"pnpm":old/"projected/store/v11/files","metadata":p/"projected","sqlite":old/"sqlite"}
    from executor_authority import dependency_policy
    from source_provenance import canonical
    import hashlib
    policy=d/"authority.json";raw=canonical(dict(schemaVersion=1,**dependency_policy()));policy.write_bytes(raw);policy.chmod(0o444)
    m=DependencyExecutor.from_authority(d,policy,hashlib.sha256(raw).hexdigest());token=m.install_dependency(p/"combined.json",roots)
    try:
        import shutil
        bad=d/"tampered";shutil.copytree(roots["metadata"],bad)
        f=next(bad.rglob("*.jsonl"));f.write_bytes(f.read_bytes()+b"tampered")
        before=_AUTHORITY_BUDGET.used
        try:m.install_dependency(p/"combined.json",dict(roots,metadata=bad))
        except ValueError as e:assert "cache integrity mismatch metadata" in str(e)
        else:raise AssertionError("tampered metadata")
        assert _AUTHORITY_BUDGET.used==before
        print("METADATA_TAMPERING_REJECTED",flush=True)
        for kind,source in [("go",go.parent/"source"),("pnpm",old/"projected/source")]:
            try:m.execute_dependency(object(),kind,source)
            except ValueError:pass
            else:raise AssertionError("stale token")
            print(kind,m.execute_dependency(token,kind,source).decode(),flush=True)
            try:m.execute_dependency(token,kind,source,missing=True)
            except RuntimeError as e:assert ("module lookup disabled" if kind=="go" else "ERR_PNPM_NO_OFFLINE_TARBALL") in str(e)
            else:raise AssertionError("missing accepted")
        try:m.install_dependency(p/"combined.json",roots)
        except ValueError as e:assert "capacity" in str(e)
        else:raise AssertionError("capacity")
        print("CAPACITY_REJECTED",flush=True)
        m.retire_dependency();assert _AUTHORITY_BUDGET.used==0
        new=m.install_dependency(p/"combined.json",roots)
        try:m.execute_dependency(token,"go",go.parent/"source")
        except ValueError:pass
        else:raise AssertionError("old token")
        m.execute_dependency(new,"go",go.parent/"source");print("GENERATION_REPLACED",flush=True)
        print("ACCOUNTING",_AUTHORITY_BUDGET.used,flush=True)
    finally:m.close()
    assert _AUTHORITY_BUDGET.used==0
    print("RELEASED")
if __name__=="__main__":main(*map(Path,sys.argv[1:]))
