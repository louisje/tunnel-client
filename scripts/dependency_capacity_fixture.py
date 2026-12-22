"""Combined physical store candidate, with actual shared dedup and SQLite."""
import sys,json,hashlib
from pathlib import Path
from dependency_cache_sealing import inventory,admit
from source_provenance import canonical
from toolchain_storage import Budget
def main(d,a,c,g):
    groups=json.loads((d/"groups.json").read_text())
    roots={"go":g,"ui":c/"stage","go-cache":Path(Path("/tmp/tunnel-l62d4-boundary.latest").read_text().strip())/"nonempty/cache","pnpm":d/"projected/store/v11/files","metadata":d/"projected/metadata"}
    sqlite=d/"sqlite";sqlite.mkdir()
    import shutil
    shutil.copy2(d/"projected/store/v11/index.db",sqlite/"index.db");roots["sqlite"]=sqlite
    for k in ("metadata","sqlite"):groups[k]=inventory(roots[k])
    raw=canonical(groups);(d/"combined.json").write_bytes(raw)
    b=Budget(480*1024**2);s=admit(roots,raw,hashlib.sha256(raw).hexdigest(),b)
    try:
        print("combined actual",s.size,"remaining",b.limit-b.used,flush=True)
        (d/"combined-accounting.json").write_text(json.dumps(b.snapshot()))
    finally:s.close()
    assert b.used==0
if __name__=="__main__":main(*map(Path,sys.argv[1:]))
