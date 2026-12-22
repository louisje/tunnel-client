"""Verify content-addressed blob names against actual SHA512 and historical inventory."""
import hashlib,stat
from pathlib import Path
def verify_blobs(root,expected):
    root=Path(root)
    actual={}
    for p in root.glob("*/*"):
        if not stat.S_ISREG(p.lstat().st_mode):raise ValueError("nonregular blob")
        name=p.relative_to(root).as_posix()
        digest=hashlib.file_digest(p.open("rb"),"sha512").hexdigest()
        if name.replace("/","").removesuffix("-exec")!=digest:raise ValueError("blob mismatch "+name)
        actual[name]=digest
    if actual!=expected:raise ValueError("blob inventory mismatch")
    return len(actual)
