"""Target-specific selected Go inputs; not a complete module-cache attestation."""
import json
import base64
import hashlib
import os
import stat
import zipfile
from pathlib import Path
from build_provenance import digest, TARGETS
from source_provenance import canonical, verify_manifest

INPUT_FIELDS = ("GoFiles", "CgoFiles", "CFiles", "CXXFiles", "MFiles",
                "HFiles", "FFiles", "SFiles", "SwigFiles", "SwigCXXFiles",
                "SysoFiles", "EmbedFiles")


def objects(raw):
    decoder = json.JSONDecoder()
    while raw.strip():
        raw = raw.lstrip()
        obj, end = decoder.raw_decode(raw)
        if not isinstance(obj, dict):
            raise ValueError("expected JSON object")
        yield obj
        raw = raw[end:]


def inventory(raw, root, goroot, cache, flavor, source_raw):
    root, goroot, cache = map(lambda p: Path(p).resolve(), (root, goroot, cache))
    sums = {tuple(line.split()) for line in (root/"go.sum").read_text().splitlines()}
    source = {f["path"]: f["sha256"] for f in json.loads(source_raw)["files"]}
    modules, packages = {}, {}
    for pkg in objects(raw):
        name = pkg["ImportPath"]
        if name in packages or pkg.get("Error") or pkg.get("DepsErrors") or pkg.get("Incomplete"):
            raise ValueError("invalid package: "+name)
        mod = pkg.get("Module")
        if mod and mod.get("Replace"):
            raise ValueError("module replacement unsupported")
        if pkg.get("Standard"):
            base, origin = goroot/"src", "stdlib"
        elif mod and mod.get("Main"):
            base, origin = root, "main"
        elif mod:
            base = Path(mod["Dir"]).resolve()
            if not base.is_relative_to(cache):
                raise ValueError("module outside cache")
            path, version = mod["Path"], mod["Version"]
            for suffix,key in [("","Sum"),("/go.mod","GoModSum")]:
                if (path,version+suffix,mod.get(key)) not in sums:
                    raise ValueError("module checksum missing or mismatch: "+path)
            if base != cache/(escape_module(path)+"@"+escape_module(version)):
                raise ValueError("module cache path mismatch")
            origin = path+"@"+version
            entry = {k:mod[k] for k in ("Path","Version","Sum","GoModSum")}
            if origin in modules and modules[origin] != entry:
                raise ValueError("inconsistent module metadata")
            modules[origin] = entry
        else:
            raise ValueError("unknown package origin: "+name)
        prefix = "" if origin == "stdlib" else ("github.com/openai/tunnel-client" if origin == "main" else mod["Path"])
        if prefix and name != prefix and not name.startswith(prefix+"/"):
            raise ValueError("package outside module namespace")
        relative_dir = name[len(prefix):].lstrip("/") if prefix else name
        directory = Path(pkg["Dir"])
        if directory.resolve() != directory or directory != base/relative_dir:
            raise ValueError("package directory mismatch")
        if not directory.is_relative_to(base):
            raise ValueError("package outside origin")
        files = {}
        for field in INPUT_FIELDS:
            for filename in pkg.get(field, []):
                validate_path(filename)
                p = directory/filename
                if p.resolve() != p or not p.is_relative_to(directory) or ".." in Path(filename).parts or not p.is_file():
                    raise ValueError("unsupported input: "+filename)
                relative = p.relative_to(base).as_posix()
                value = digest(p.read_bytes())
                if origin == "main" and source.get(relative) != value:
                    raise ValueError("main input not bound to source: "+relative)
                files[relative] = value
        packages[name] = {"origin":origin,"files":files,"imports":sorted(pkg.get("Imports",[]))}
    target = "github.com/openai/tunnel-client/"+TARGETS[flavor][2:]
    if target not in packages:
        raise ValueError("missing target")
    for pkg in packages.values():
        if any(dep not in packages and dep != "C" for dep in pkg["imports"]):
            raise ValueError("missing imported package")
    seen, pending = set(), [target]
    while pending:
        name = pending.pop()
        if name in seen or name == "C":
            continue
        seen.add(name)
        pending.extend(packages[name]["imports"])
    if seen != set(packages):
        raise ValueError("unreachable package")
    return {"schemaVersion":1,"scope":"selected-package-inputs","flavor":flavor,
            "sourceSHA256":digest(source_raw),"modules":modules,"packages":packages}


def verify(raw, actual):
    verify_manifest(raw, actual)


def hash1(entries):
    h = hashlib.sha256()
    for name, value in sorted(entries.items(), key=lambda item: item[0].encode()):
        if "\n" in name:
            raise ValueError("newline in module path")
        h.update((value+"  "+name+"\n").encode())
    return "h1:"+base64.b64encode(h.digest()).decode()


def escape_module(value):
    if not value or any(part in ("", ".", "..") for part in value.split("/")) or any(c in value for c in "!\\\n"):
        raise ValueError("invalid module path")
    return "".join("!"+c.lower() if "A" <= c <= "Z" else c for c in value)


def validate_path(name):
    if not name or any(x in ("", ".", "..") for x in name.split("/")) or any(c in name for c in "\\\n\r\0:"):
        raise ValueError("invalid relative path")


def zip_hash(path, origin):
    entries = {}
    if path.resolve() != path or not path.is_file():
        raise ValueError("missing or unsupported module ZIP")
    with zipfile.ZipFile(path) as archive:
        for item in archive.infolist():
            name = item.filename
            validate_path(name)
            if not name.startswith(origin+"/") or name in entries or item.is_dir():
                raise ValueError("invalid module ZIP entry")
            mode = item.external_attr >> 16
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                raise ValueError("nonregular ZIP entry")
            with archive.open(item) as f:
                entries[name] = hashlib.file_digest(f, "sha256").hexdigest()
    return hash1(entries)


def verify_modules(modules, cache, *, require_zip=True):
    cache = Path(cache).resolve()
    result = {}
    for origin, mod in sorted(modules.items()):
        path, version = mod["Path"], mod["Version"]
        escaped = escape_module(path)
        ver = escape_module(version)
        if "/" in ver or origin != path+"@"+version:
            raise ValueError("invalid module identity")
        directory = cache/(escaped+"@"+ver)
        gomod = cache/"cache/download"/escaped/"@v"/(ver+".mod")
        if directory.resolve() != directory or not directory.is_dir() or gomod.resolve() != gomod:
            raise ValueError("invalid cache location")
        entries = {}
        for parent, dirs, files in os.walk(directory, followlinks=False):
            for name in dirs+files:
                p = Path(parent)/name
                mode = p.lstat().st_mode
                if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    raise ValueError("unsupported module input")
                if stat.S_ISREG(mode):
                    entries[origin+"/"+p.relative_to(directory).as_posix()] = digest(p.read_bytes())
        actual = hash1(entries)
        modsum = hash1({"go.mod":digest(gomod.read_bytes())})
        if actual != mod["Sum"] or modsum != mod["GoModSum"]:
            raise ValueError("module content checksum mismatch: "+origin)
        archive = gomod.with_suffix(".zip")
        # A sealed build cache contains extracted inputs and .mod files, and
        # need not retain duplicate ZIPs. Their h1 values are checked against
        # go.sum above. ZIP verification remains mandatory for archive admission.
        entry = {"Sum":actual,"GoModSum":modsum,"files":len(entries)}
        if require_zip:
            zipped = zip_hash(archive, origin)
            if zipped != actual:
                raise ValueError("module ZIP checksum mismatch: "+origin)
            entry["ZipSum"] = zipped
        result[origin] = entry
    return result


def bind_build(closure, record):
    if closure["flavor"] != record["flavor"] or closure["sourceSHA256"] != record["sourceSHA256"]:
        raise ValueError("build identity mismatch")
    return dict(closure, buildSHA256=digest(canonical(record)),
                platform={k:record["effective"][k] for k in ("GOOS","GOARCH","CGO_ENABLED")})
