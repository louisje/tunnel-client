"""Local snapshot and explicit environment primitives; not a hermetic sandbox."""
import os
import stat
import hashlib
from pathlib import Path
from source_provenance import canonical, verify_manifest
from build_provenance import digest


def inventory(root):
    root=Path(root)
    if root.resolve(strict=True)!=root or not root.is_dir():
        raise ValueError("noncanonical input root")
    entries={}
    def fail(error):
        raise error
    for parent,dirs,files in os.walk(root,followlinks=False,onerror=fail):
        for name in sorted(dirs+files):
            p=Path(parent)/name
            rel=p.relative_to(root).as_posix()
            st=p.lstat()
            if stat.S_ISDIR(st.st_mode):
                entries[rel]={"directory":True}
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:
                raise ValueError("linked or nonregular input: "+rel)
            with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),"rb") as f:
                before=os.fstat(f.fileno())
                h=hashlib.file_digest(f,"sha256").hexdigest()
                after=os.fstat(f.fileno())
            def identity(x):
                return (x.st_dev,x.st_ino,x.st_mode,x.st_nlink,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
            if identity(st)!=identity(before) or identity(before)!=identity(after):
                raise ValueError("input changed: "+rel)
            entries[rel]={"sha256":h,"mode":stat.S_IMODE(st.st_mode),"size":st.st_size}
    return entries


def stage_source(root,dest,source):
    root=Path(root).resolve(strict=True);dest=Path(dest)
    if dest.resolve()!=dest or dest.is_relative_to(root) or dest.exists():
        raise ValueError("unsafe stage destination")
    dest.mkdir()
    seen=set()
    for entry in source["files"]:
        name=entry["path"]
        if name in seen or any(x in ("",".","..",".git") for x in name.split("/")) or "\\" in name:
            raise ValueError("invalid source path")
        seen.add(name)
        p=root/name
        if p.resolve()!=p or not p.is_file():
            raise ValueError("invalid source file")
        data=p.read_bytes()
        if digest(data)!=entry["sha256"]:
            raise ValueError("source mismatch")
        target=dest/name;target.parent.mkdir(parents=True,exist_ok=True)
        with target.open("xb") as f:f.write(data)
        target.chmod(0o555 if entry["executable"] else 0o444)
    return inventory(dest)


def ui_environment(node,home,tmp,assets,corepack_home):
    paths=[Path(x) for x in (node,home,tmp,assets,corepack_home)]
    if any(not p.is_absolute() or p.resolve()!=p for p in paths):
        raise ValueError("noncanonical environment path")
    return {"PATH":str(paths[0].parent)+":/usr/bin:/bin","HOME":str(home),
            "TMPDIR":str(tmp),"COREPACK_HOME":str(corepack_home),
            "COREPACK_ENABLE_NETWORK":"0","COREPACK_ENABLE_AUTO_PIN":"0",
            "CI":"true","LC_ALL":"C","TZ":"UTC","ADMIN_UI_ASSETS_DIR":str(assets)}


def verify_prepost(raw,root):
    verify_manifest(raw,inventory(root))
