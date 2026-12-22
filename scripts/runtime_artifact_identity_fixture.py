#!/usr/bin/env python3
"""Local L6.4a integration fixture; never builds/releases production artifacts."""
import json
import os
from pathlib import Path
import subprocess
import sys

import build_provenance as bp
from source_provenance import canonical, capture, verify_manifest


def main():
    if len(sys.argv) != 2:
        raise ValueError("usage: python3 -B scripts/runtime_artifact_identity_fixture.py <evidence-dir>")
    root = Path(__file__).resolve().parent.parent
    out = Path(sys.argv[1]).resolve(strict=True)
    if out.is_relative_to(root) or not out.is_dir():
        raise ValueError("evidence directory must be outside repository")
    values = json.loads(subprocess.check_output(
        ["go", "env", "-json", "GOROOT", "GOCACHE", "GOMODCACHE", "GOOS", "GOARCH"], cwd=root))
    go = Path(values["GOROOT"]) / "bin/go"
    env = bp.build_environment(values["GOOS"], values["GOARCH"], values["GOCACHE"], values["GOMODCACHE"])
    # This is expressly a local dirty inventory and host build, not a sealed or
    # release source snapshot. The external caller verifies the exact records.
    source = canonical(capture(root))
    (out / "source.json").write_bytes(source)
    head = json.loads(source)["head"]
    for name, flavor in [(f, f) for f in bp.TARGETS] + [("runtime-rebuild", "runtime")]:
        rec = bp.identity(root, source, go, env, flavor)
        raw = canonical(rec)
        bp.verify_record(raw, bp.identity(root, source, go, env, flavor))
        (out / (name + ".build.json")).write_bytes(raw)
        if name == "runtime-rebuild" and raw != (out / "runtime.build.json").read_bytes():
            raise ValueError("same-command rebuild build identity changed")
        binary = out / name
        cmd = [str(go), "build", *bp.FLAGS, "-ldflags", bp.linker_flags(rec, head), "-o", str(binary), bp.TARGETS[flavor]]
        (out / (name + ".command.json")).write_bytes(canonical({"argv":cmd,"environment":env}))
        subprocess.run(cmd, cwd=root, env=env, check=True)
        metadata = subprocess.check_output([str(go), "version", "-m", str(binary)], env=env, text=True)
        bp.verify_binary_metadata(rec, metadata)
        (out / (name + ".metadata")).write_text(metadata)
        version = subprocess.check_output([str(binary), "--version"], env=env, text=True)
        bp.verify_version_output(rec, head, version)
        (out / (name + ".version")).write_text(version)
        print("PASS", name, "existing build-record/metadata/version verification", flush=True)
    verify_manifest(source, capture(root))
    subprocess.run([str(go), "run", "-mod=readonly", "./scripts/runtimeartifactfixture", str(out)], cwd=root, env=env, check=True)
    verify_manifest(source, capture(root))
    print("PASS unchanged local source inventory after build and verification", flush=True)


if __name__ == "__main__":
    main()
