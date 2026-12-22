"""Pinned cache snapshot admission; cooperative local fixture."""
import hashlib,json,stat
from pathlib import Path
from toolchain_storage import SealedStore
from source_provenance import canonical

def inventory(root):
    root=Path(root);files={}
    for p in sorted(root.rglob("*")):
        st=p.lstat()
        if stat.S_ISDIR(st.st_mode):continue
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:raise ValueError("unsupported cache entry")
        with p.open("rb") as f:h=hashlib.file_digest(f,"sha256").hexdigest()
        files[p.relative_to(root).as_posix()]={"sha256":h,"size":st.st_size,"executable":bool(st.st_mode&0o100)}
    return files

def admit(roots,raw,pin,budget):
    if hashlib.sha256(raw).hexdigest()!=pin:raise ValueError("manifest pin mismatch")
    groups=json.loads(raw)
    if canonical(groups)!=raw or set(groups)!=set(roots):raise ValueError("manifest schema")
    for name,root in roots.items():
        if inventory(root)!=groups[name]:raise ValueError("cache integrity mismatch "+name)
    return SealedStore(groups,roots,{k:sum(e["size"] for e in v.values())+1 for k,v in groups.items()},budget,{k:raw for k in groups})
