"""Scoped Admin UI source and generated asset inventory."""
import json
from pathlib import Path
from build_provenance import digest
from source_provenance import canonical, verify_manifest

ASSETS = {"app.js", "styles.css", "index.html"}


def source_inputs(root, source_raw):
    root = Path(root).resolve()
    entries = {}
    for entry in json.loads(source_raw)["files"]:
        name = entry["path"]
        if name != "package.json" and not name.startswith("adminui/"):
            continue
        if any(part in ("", ".", "..", "node_modules", "dist") for part in name.split("/")):
            raise ValueError("unexpected UI source input")
        p = root/name
        if p.resolve() != p or not p.is_file() or digest(p.read_bytes()) != entry["sha256"]:
            raise ValueError("UI source mismatch: "+name)
        entries[name] = entry["sha256"]
    required = {"package.json","adminui/package.json","adminui/pnpm-lock.yaml",
                "adminui/pnpm-workspace.yaml","adminui/scripts/build.mjs",
                "adminui/vite.config.ts","adminui/index.prod.html"}
    if not required <= entries.keys():
        raise ValueError("missing UI source input")
    return entries


def stage(root, destination, entries):
    root, destination = Path(root).resolve(), Path(destination)
    if destination.exists() or destination.resolve().is_relative_to(root):
        raise ValueError("stage must be new and outside source")
    destination.mkdir()
    for name, expected in sorted(entries.items()):
        if name != "package.json" and not name.startswith("adminui/"):
            raise ValueError("unexpected stage input")
        if any(part in ("", ".", "..", "node_modules", "dist") for part in name.split("/")):
            raise ValueError("invalid stage path")
        p = root/name
        if p.resolve() != p or not p.is_file():
            raise ValueError("unsupported stage input")
        data = p.read_bytes()
        if digest(data) != expected:
            raise ValueError("stage input changed")
        target = destination/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def asset_manifest(directory, source_raw, inputs, toolchain):
    directory = Path(directory)
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("invalid asset directory")
    if {p.name for p in directory.iterdir()} != ASSETS:
        raise ValueError("unexpected asset set")
    assets = {}
    for name in sorted(ASSETS):
        p = directory/name
        if p.resolve() != p or not p.is_file():
            raise ValueError("unsupported asset")
        data = p.read_bytes()
        if not data:
            raise ValueError("empty asset")
        assets[name] = {"sha256":digest(data),"size":len(data)}
    return {"schemaVersion":1,"scope":"adminui-generated-assets",
            "sourceSHA256":digest(source_raw),"inputs":inputs,
            "toolchain":toolchain,"assets":assets}


def verify(raw, actual):
    verify_manifest(raw, actual)


def tree_inventory(root):
    """Hash regular files and record only internal, resolvable symlinks."""
    import os
    import stat
    root = Path(root).resolve(strict=True)
    result = {}
    for parent, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs+files):
            p = Path(parent)/name
            rel = p.relative_to(root).as_posix()
            mode = p.lstat().st_mode
            if stat.S_ISLNK(mode):
                target = os.readlink(p)
                resolved = p.resolve(strict=True)
                if Path(target).is_absolute() or not resolved.is_relative_to(root):
                    raise ValueError("external symlink: "+rel)
                result[rel] = {"link":target}
            elif stat.S_ISREG(mode):
                result[rel] = {"sha256":digest(p.read_bytes()),"executable":bool(mode & 0o111)}
            elif not stat.S_ISDIR(mode):
                raise ValueError("unsupported tree entry: "+rel)
    return result


def store_inventory(root):
    import hashlib
    import re
    root = Path(root).resolve(strict=True)
    result = {}
    for p in root.glob("*/*"):
        name = p.parent.name+p.name
        if not re.fullmatch(r"[0-9a-f]{128}(-exec)?",name) or p.resolve()!=p or not p.is_file():
            raise ValueError("invalid store entry")
        actual = hashlib.sha512(p.read_bytes()).hexdigest()
        if actual != name.removesuffix("-exec"):
            raise ValueError("store content mismatch: "+name)
        result[p.relative_to(root).as_posix()] = actual
    if not result:
        raise ValueError("empty store")
    return result


def verify_lock(before, after):
    if before != after:
        raise ValueError("lockfile changed")


def version_policy(expected, actual, allow_mismatch=False):
    if expected != actual and not allow_mismatch:
        raise ValueError("toolchain version mismatch")
    return {"expected":expected,"actual":actual,"matches":expected==actual}
