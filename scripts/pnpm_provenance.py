"""Local cached package manager inventory; cache receipt is not tarball proof."""
import json,re
from pathlib import Path
from immutable_inputs import inventory
from node_provenance import elf,file_record
from source_provenance import canonical,verify_manifest

def capture(pnpm,corepack,pin):
    p=Path(pnpm);c=Path(corepack)
    m=re.fullmatch(r"pnpm@([0-9]+\.[0-9]+\.[0-9]+)\+(sha512\.[0-9a-f]{128})",pin)
    if not m:raise ValueError("package manager pin")
    version,digest=m.groups()
    receipt=json.loads((p/".corepack").read_bytes())
    if receipt["locator"]!={"name":"pnpm","reference":version+"+"+digest} or receipt["hash"]!=digest:raise ValueError("cache receipt mismatch")
    if json.loads((p/"package.json").read_bytes())["version"]!=version:raise ValueError("version mismatch")
    trees={"pnpm":inventory(p),"corepack":inventory(c)}
    native=elf(p/"pnpm-native")
    if native["interpreter"]!="/lib/ld-linux-aarch64.so.1" or native["searchPaths"]:raise ValueError("native loader policy")
    launchers={}
    for label,root in (("pnpm",p),("corepack",c)):
        for name,e in trees[label].items():
            if "size" not in e or not e["mode"]&0o111:continue
            with (root/name).open("rb") as f:prefix=f.read(256)
            launchers[label+"/"+name]="ELF" if prefix.startswith(b"\x7fELF") else prefix.splitlines()[0].decode("utf-8","replace") if prefix.startswith(b"#!") else "no-shebang"
    if trees!={"pnpm":inventory(p),"corepack":inventory(c)}:raise ValueError("distribution changed")
    return {"schemaVersion":1,"scope":"local-cache-not-tarball-proof","pin":pin,"version":version,"corepackVersion":json.loads((c/"package.json").read_bytes())["version"],"trees":trees,"native":native,"launchers":launchers}
def verify(raw,pnpm,corepack,pin):
    verify_manifest(raw,capture(pnpm,corepack,pin))
