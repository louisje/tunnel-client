"""Read-only PNPM v11 index key binding; scoped inline record and installed file validation."""
import sqlite3
from pathlib import Path
import json
from build_provenance import digest


def selected_keys(lock, modules, database):
    import yaml
    packages = yaml.safe_load(Path(lock).read_text())["packages"]
    selected = {}
    modules = Path(modules).resolve(strict=True)
    with sqlite3.connect(Path(database).resolve().as_uri()+"?mode=ro", uri=True) as db:
        for p in sorted((modules/".pnpm").glob("*/node_modules/*")):
            candidates = list(p.iterdir()) if p.name.startswith("@") and not p.is_symlink() else [p]
            for package in candidates:
                if package.is_symlink() or not (package/"package.json").is_file():
                    continue
                meta=json.loads((package/"package.json").read_text())
                identity=meta["name"]+"@"+meta["version"]
                sri=packages[identity]["resolution"]["integrity"]
                key=sri+"\t"+identity
                row=db.execute("SELECT data FROM package_index WHERE key=?", (key,)).fetchone()
                if row is None:
                    raise ValueError("missing lockfile index binding: "+identity)
                selected[package.relative_to(modules).as_posix()]={"identity":identity,"integrity":sri,"indexSHA256":digest(row[0])}
    return selected


def decode_record(raw):
    """Decode the observed msgpackr inline record subset, rejecting unknown extensions."""
    import msgpack
    import io
    stream=io.BytesIO(raw)
    structures={}
    def read(depth=0):
        if depth > 64: raise ValueError("record nesting limit")
        tag=stream.read(1)
        if not tag:
            raise ValueError("truncated record")
        n=tag[0]
        if n==0xd4:
            if stream.read(1)!=b"r":
                raise ValueError("unknown record extension")
            ident=stream.read(1)
            keys=read(depth+1)
            if len(ident)!=1 or not 64<=ident[0]<=127 or ident[0] in structures or not isinstance(keys,list) or any(not isinstance(k,str) for k in keys) or len(set(keys))!=len(keys):
                raise ValueError("invalid record definition")
            structures[ident[0]]=keys
            return {k:read(depth+1) for k in keys}
        if n in structures:
            return {k:read(depth+1) for k in structures[n]}
        if 0x80<=n<=0x8f or n in (0xde,0xdf):
            count=n&15 if n<=0x8f else int.from_bytes(stream.read(2 if n==0xde else 4),"big")
            if count > len(raw): raise ValueError("invalid map size")
            result={}
            for _ in range(count):
                k=read(depth+1)
                if not isinstance(k,str) or k in result: raise ValueError("invalid map key")
                result[k]=read(depth+1)
            return result
        if 0x90<=n<=0x9f or n in (0xdc,0xdd):
            count=n&15 if n<=0x9f else int.from_bytes(stream.read(2 if n==0xdc else 4),"big")
            if count > len(raw): raise ValueError("invalid array size")
            return [read(depth+1) for _ in range(count)]
        stream.seek(-1,1)
        unpacker=msgpack.Unpacker(stream,raw=False,read_size=1)
        value=next(unpacker)
        if isinstance(value,msgpack.ExtType): raise ValueError("unsupported extension")
        return value
    result=read()
    if stream.read(1) or not isinstance(result,dict): raise ValueError("invalid record tail")
    return result


class InstalledMismatch(ValueError):
    pass


def verify_file(package, name, record, store):
    import hashlib
    import re
    if any(x in ("", ".", "..") for x in name.split("/")) or "\\" in name:
        raise ValueError("invalid indexed path")
    package=Path(package).resolve(strict=True)
    p=package/name
    if type(record.get("size")) is not int or record["size"]<0 or type(record.get("mode")) is not int or not 0<=record["mode"]<=0o777:
        raise ValueError("invalid file record")
    h=record["digest"]
    if not re.fullmatch("[0-9a-f]{128}",h):
        raise ValueError("invalid indexed digest")
    blob=Path(store)/h[:2]/(h[2:]+("-exec" if record["mode"]&0o111 else ""))
    if blob.resolve()!=blob or not blob.is_file():
        raise ValueError("missing indexed blob")
    data=blob.read_bytes()
    if hashlib.sha512(data).hexdigest()!=h or len(data)!=record["size"]:
        raise ValueError("indexed blob mismatch")
    if p.resolve()!=p or not p.is_file():
        raise ValueError("invalid installed file")
    actual=p.read_bytes()
    if actual!=data or bool(p.stat().st_mode&0o111)!=bool(record["mode"]&0o111):
        raise InstalledMismatch("installed file mismatch")


def verify_transformation(identity, name, installed, original, native=None):
    import stat
    p=Path(installed)
    if p.is_symlink() or not p.is_file():
        raise ValueError("invalid transformed file")
    if identity=="esbuild@0.21.5" and name=="bin/esbuild" and native is not None:
        if p.read_bytes()==Path(native).read_bytes() and p.stat().st_mode&0o111:
            return "native-esbuild"
    if identity=="lz-string@1.5.0" and name=="bin/bin.js":
        if p.read_bytes()==Path(original).read_bytes() and stat.S_IMODE(p.stat().st_mode)==0o755:
            return "bin-executable"
    raise ValueError("unexpected transformation")


def verify_launcher(path, root, indexed):
    import re
    p=Path(path); root=Path(root).resolve()
    text=p.read_text()
    targets=re.findall(r"^# cmd-shim-target=(.+)$",text,re.M)
    if len(targets)!=1 or Path(targets[0]).is_absolute():
        raise ValueError("invalid shim target")
    target=(p.parent/targets[0]).resolve(strict=True)
    if not target.is_relative_to(root) or target.relative_to(root).as_posix() not in indexed:
        raise ValueError("unbound shim target")
    if not text.startswith("#!/bin/sh\n") or not p.stat().st_mode&0o111:
        raise ValueError("invalid shim")
    commands=[line.strip() for line in text.splitlines() if line.strip().startswith("exec ")]
    if not commands:
        raise ValueError("missing exec")
    for command in commands:
        paths=re.findall(r'"\$basedir_(?:abs|win)/([^"]+)"',command)
        if paths != [targets[0]] or not command.endswith(' "$@"'):
            raise ValueError("shim exec target or arguments mismatch")
    return target.relative_to(root).as_posix()


def verify_coverage(installed, indexed, generated):
    actual={name for name,value in installed.items() if "sha256" in value}
    if indexed & generated or actual != indexed | generated:
        raise ValueError("installed file coverage mismatch")
