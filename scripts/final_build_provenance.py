"""Final local build admission. Policy pins must come from a trusted caller.

The generation is an in-process capability. The canonical receipt binds the
source, complete sealed view inventory, selected dependency closure and build
record. Local fixture pins do not authorize a release.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from dataclasses import dataclass

import build_provenance as bp
import dependency_provenance as deps
from release_platform import Target, disk_host, record_target, verification_mode
from source_provenance import canonical, unique_object


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def decode(raw):
    value = json.loads(raw, object_pairs_hook=unique_object)
    if canonical(value) != raw:
        raise ValueError("noncanonical provenance")
    return value


def source_binding(source_raw, files, head):
    source = decode(source_raw)
    if source["head"] != head or not isinstance(head, str) or len(head) not in (40, 64) or any(c not in "0123456789abcdef" for c in head):
        raise ValueError("source HEAD mismatch")
    entries = source["files"]
    expected = {r["path"]: (r["sha256"], r["executable"]) for r in entries}
    actual = {p: (r["sha256"], r["executable"]) for p, r in files.items()}
    if len(expected) != len(entries) or expected != actual:
        raise ValueError("sealed source inventory mismatch")
    return source


def sandbox_go(roots, cache, *args, target="linux/arm64"):
    """Run the admitted Go tool with the build's offline filesystem policy."""
    from isolated_build import filtered_command
    from unified_executor import bounded_mounts
    src, go, modules = map(Path, roots)
    cache = Path(cache)
    disk_host()
    t=Target(target)
    env = bp.build_environment(t.goos, t.goarch, "/work/cache", "/modules")
    env.update(GOROOT="/go", HOME="/work", TMPDIR="/tmp", XDG_CONFIG_HOME="/work")
    cmd = ["/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-net",
           "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session",
           "--cap-drop", "ALL", "--clearenv", "--proc", "/proc", "--dev", "/dev",
           "--tmpfs", "/tmp", "--ro-bind", str(src), "/src", "--ro-bind", str(go), "/go",
           "--ro-bind", str(modules), "/modules", "--bind", str(cache), "/work"]
    for key, value in sorted(env.items()):
        cmd += ["--setenv", key, value]
    cmd += ["--remount-ro", "/", "--chdir", "/src", "/go/bin/go", *args]
    cmd = bounded_mounts(cmd, cache)
    with filtered_command(cmd) as (command, fds):
        return subprocess.check_output(command, pass_fds=fds, text=True)


def build_inputs(roots, source_raw, view_raw, head, flavor, cache, *, target="linux/arm64"):
    src, go, modules = map(Path, roots)
    views = decode(view_raw)
    source = source_binding(source_raw, views["files"]["src"], head)
    if flavor not in bp.TARGETS:
        raise ValueError("build flavor")
    t=Target(target)
    host=disk_host()
    keys = ("GOVERSION", "GOOS", "GOARCH", "CGO_ENABLED", "GOFLAGS", "GOWORK",
            "GOTOOLCHAIN", "GOENV", "GOEXPERIMENT", t.go_setting)
    effective = json.loads(sandbox_go(roots, cache, "env", "-json", *keys, target=target))
    expected = dict(GOOS=t.goos, GOARCH=t.goarch, CGO_ENABLED="0", GOFLAGS="",
                    GOWORK="off", GOTOOLCHAIN="local", GOENV="", GOEXPERIMENT="")
    host_env=json.loads(sandbox_go(roots,cache,"env","-json","GOHOSTOS","GOHOSTARCH",target=target))
    if host_env != dict(GOHOSTOS=host.goos,GOHOSTARCH=host.goarch):
        raise ValueError("Go toolchain host mismatch")
    if any(effective.get(k) != v for k,v in expected.items()):
        raise ValueError("effective build environment mismatch")
    import re
    if not re.fullmatch(r"go[0-9]+\.[0-9]+\.[0-9]+", effective["GOVERSION"]):
        raise ValueError("toolchain version")
    launcher_sha = sha((go / "bin/go").read_bytes())
    if launcher_sha != views["files"]["go"]["bin/go"]["sha256"]:
        raise ValueError("toolchain launcher pin")
    if host != Target(target) or host.platform != "linux/arm64":
        record_host=host.platform
    else:
        record_host=None
    locks = {name: sha((src/name).read_bytes()) for name in ("go.mod", "go.sum")}
    if any(locks[n] != views["files"]["src"][n]["sha256"] for n in locks):
        raise ValueError("source lock mismatch")
    record = dict(schemaVersion=1, sourceSHA256=sha(source_raw), flavor=flavor,
                  target=bp.TARGETS[flavor], toolchain=dict(version=effective["GOVERSION"],
                  launcherSHA256=launcher_sha), effective=effective, flags=list(bp.FLAGS),
                  locks=locks, environmentPolicy="offline-go-v1")
    if record_host is not None:
        record["toolchain"]["host"]=record_host
    listing = sandbox_go(roots, cache, "list", *bp.FLAGS, "-deps", "-json", bp.TARGETS[flavor], target=target)
    # Translate only Go's path fields into the independently mounted views.
    def host_path(value):
        p = Path(value)
        for prefix, root in ((Path("/src"),src),(Path("/go"),go),(Path("/modules"),modules)):
            if p.is_relative_to(prefix):
                return str(root / p.relative_to(prefix))
        raise ValueError("unexpected Go input path: " + value)
    packages = []
    for pkg in deps.objects(listing):
        if "Dir" in pkg:
            pkg["Dir"] = host_path(pkg["Dir"])
        if pkg.get("Module") and "Dir" in pkg["Module"]:
            pkg["Module"]["Dir"] = host_path(pkg["Module"]["Dir"])
        packages.append(json.dumps(pkg))
    closure = deps.inventory("\n".join(packages), src, go, modules, flavor, source_raw)
    return record, deps.bind_build(closure, record), source


@dataclass(frozen=True)
class FinalAuthorization:
    generation: object
    source: bytes
    views: bytes
    receipt: bytes
    pin: str

    def check(self, generation, store_metadata=None):
        if generation is not self.generation or sha(self.receipt) != self.pin:
            raise ValueError("generation or provenance pin mismatch")
        r = decode(self.receipt)
        if (set(r) != {"schemaVersion", "head", "flavor", "sourceSHA256", "viewsSHA256",
                        "buildSHA256", "closureSHA256", "build", "closure"}
            or r["schemaVersion"] != 1 or r["sourceSHA256"] != sha(self.source)
            or r["viewsSHA256"] != sha(self.views)
            or r["buildSHA256"] != sha(canonical(r["build"]))
            or r["closureSHA256"] != sha(canonical(r["closure"]))
            or r["build"]["sourceSHA256"] != r["sourceSHA256"]
            or r["build"]["flavor"] != r["flavor"]
            or r["closure"]["buildSHA256"] != r["buildSHA256"]
            or r["closure"]["sourceSHA256"] != r["sourceSHA256"]
            or r["closure"]["flavor"] != r["flavor"]
            or decode(self.source)["head"] != r["head"]):
            raise ValueError("source or build receipt mismatch")
        if store_metadata is not None:
            actual, expected = decode(store_metadata), decode(self.views)
            if (actual["origins"] != expected["origins"] or actual["directories"] != expected["directories"]
                or {k: v["files"] for k,v in actual["views"].items()} != expected["files"]):
                raise ValueError("sealed view authority mismatch")
        return r

    def validate(self, generation, store_metadata, roots, cache):
        receipt = self.check(generation, store_metadata)
        record, closure, source = build_inputs(roots, self.source, self.views, receipt["head"],
                                               receipt["flavor"], cache, target=record_target(receipt["build"]).platform)
        if (sha(canonical(record)) != receipt["buildSHA256"]
            or sha(canonical(closure)) != receipt["closureSHA256"]
            or source["head"] != receipt["head"]):
            raise ValueError("build record or dependency closure mismatch")
        return record

    def verify_output(self, path, roots):
        r = decode(self.receipt)
        record = r["build"]
        path = Path(path)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256*1024**2:
            raise ValueError("output boundary")
        data = path.read_bytes()
        digest = sha(data)
        target=record_target(record)
        host=record["toolchain"].get("host","linux/arm64")
        if host!=disk_host().platform: raise ValueError("build host mismatch")
        metadata = sandbox_go(roots, path.parent, "version", "-m", "/work/" + path.name, target=target.platform)
        bp.verify_binary_metadata(record, metadata)
        from release_platform import verify_executable
        verify_executable(data,target)
        if verification_mode(target) == "cross":
            # No target execution is possible here. Keep this distinct from native acceptance.
            return dict(binary=data,binarySHA256=digest,metadata=metadata,version=None,
                        verification="cross-metadata-only",build=canonical(record),
                        receipt=self.receipt,source=self.source,views=self.views)
        # Execute only the exact hashed bytes in a fresh isolated namespace.
        fd = os.memfd_create("verified-build", os.MFD_ALLOW_SEALING | os.MFD_CLOEXEC)
        try:
            with os.fdopen(os.dup(fd), "wb") as f:
                f.write(data)
            os.fchmod(fd, 0o555)
            from trusted_launcher import SEALS
            import fcntl
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS, SEALS)
            os.lseek(fd, 0, os.SEEK_SET)
            from isolated_build import filtered_command
            args = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--cap-drop", "ALL",
                    "--clearenv", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                    "--perms", "0555", "--ro-bind-data", str(fd), "/app",
                    "--remount-ro", "/", "/app", "--version"]
            with filtered_command(args) as (cmd, fds):
                version = subprocess.check_output(cmd, pass_fds=(*fds, fd), text=True)
            bp.verify_version_output(record, r["head"], version)
        finally:
            os.close(fd)
        return dict(binary=data, binarySHA256=digest, metadata=metadata, version=version,
                    build=canonical(record), receipt=self.receipt, source=self.source,
                    views=self.views)


def authorize(generation, roots, source, views, head, flavor, cache, *, source_pin, views_pin, target="linux/arm64"):
    if sha(source) != source_pin or sha(views) != views_pin:
        raise ValueError("independent input pin mismatch")
    record, closure, _ = build_inputs(roots, source, views, head, flavor, cache, target=target)
    deps.verify_modules(closure["modules"], roots[2], require_zip=False)
    receipt = canonical(dict(schemaVersion=1, head=head, flavor=flavor,
        sourceSHA256=sha(source), viewsSHA256=sha(views), buildSHA256=sha(canonical(record)),
        closureSHA256=sha(canonical(closure)), build=record, closure=closure))
    return FinalAuthorization(generation, source, views, receipt, sha(receipt))
