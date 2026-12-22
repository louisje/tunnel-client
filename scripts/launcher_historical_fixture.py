import sys,json,fcntl,os
from pathlib import Path
from toolchain_storage import SealedStore,Budget,StoreFuse,bind_origins
from fuse_supervisor import mounted
import subprocess,hashlib
from source_provenance import canonical
d,a,c,g=map(Path,sys.argv[1:]);go=json.loads((a/"toolchain.json").read_bytes());ui=json.loads((c/"final-inputs.json").read_bytes())
groups={"go":{k:{"sha256":e["sha256"],"size":e["size"],"executable":bool(e["mode"]&0o100)} for k,e in go["files"].items() if "size" in e},"ui":{k:dict(e,size=(c/"stage"/k).stat().st_size) for k,e in ui.items()}}
origins={"go":(a/"toolchain.json").read_bytes(),"ui":(c/"final-inputs.json").read_bytes()};bind_origins(groups,origins)
from unified_executor import ExecutorManager
from executor_authority import HISTORICAL_DIGEST, historical_policy
digest=HISTORICAL_DIGEST
from source_provenance import canonical
from trusted_launcher import seal
data=(d/"audit").read_bytes();launcher_digest=hashlib.sha256(data).hexdigest();fd=seal(data,launcher_digest)
policy=canonical(dict(schemaVersion=1,launcher_sha256=launcher_digest,expected_digest=digest,go_version="go1.27.5",node_pin="22.23.3",node_actual="22.23.5",pnpm_version="12.14.0",diagnostic=True,telemetry_sha256=hashlib.sha256(b"off").hexdigest()))
p=d/"authority.json";p.write_bytes(policy);p.chmod(0o444)
try:m=ExecutorManager.from_authority(d,p,hashlib.sha256(policy).hexdigest(),launcher_fd=fd)
finally:os.close(fd)
b=m._budget
s=m.build_store(groups,{"go":g,"ui":c/"stage"},{"go":256*1024**2,"ui":224*1024**2},origins,json.loads(Path("/tmp/tunnel-l62d3d2.3zYulxQA/sealed.json").read_bytes())["directories"])
token=m.install(s)
try:
 for kind in ("go","node","pnpm","corepack"):
  print(kind,m.execute(token,kind,trace=d/(kind+".trace")).decode().strip(),flush=True)
finally:m.close()
assert b.used==0
print("RELEASED",flush=True)
