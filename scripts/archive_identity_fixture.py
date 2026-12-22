#!/usr/bin/env python3
"""Local L6.4b integration fixture using verified L6.4a binary evidence.

SPDX and cloudflared companion are test-only fixtures, not authentic release
SBOM or production companion evidence. Never publish the resulting archives.
"""
import copy
import io
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import zipfile

import archive_provenance as ap
from source_provenance import canonical


def check(ok, label):
    if not ok:
        raise ValueError(label)
    print("PASS", label, flush=True)


def rejected(call, reason, label):
    try:
        call()
    except ValueError as exc:
        check(reason in str(exc), label)
    else:
        raise ValueError("unexpected acceptance: " + label)


def main():
    if len(sys.argv) != 4:
        raise ValueError("usage: archive_identity_fixture.py <l64a-evidence-dir> <independent-SHA256SUMS-digest> <output-dir>")
    source, manifest_pin, out = Path(sys.argv[1]).resolve(strict=True), sys.argv[2], Path(sys.argv[3]).resolve(strict=True)
    root = Path(__file__).resolve().parent.parent
    if out.is_relative_to(root) or source == out:
        raise ValueError("output must be an independent external directory")
    historical = (source / "SHA256SUMS").read_bytes()
    check(ap.digest(historical) == manifest_pin, "historical L6.4a manifest pin")
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=source, check=True)
    pins = {name.removeprefix("./"): digest for digest, name in
            (line.split("  ", 1) for line in historical.decode().splitlines())}
    for flavor, binary in ap.BINARIES.items():
        artifact = (source / (flavor + ".artifact.json")).read_bytes()
        artifact_pin = pins[flavor + ".artifact.json"]
        record = ap.artifact_identity(artifact, artifact_pin)
        local = out / flavor
        local.mkdir()
        stage = local / "stage"
        stage.mkdir()
        stem = binary + "-v0.0.0-fixture-" + record["goos"] + "-" + record["goarch"]
        archive_name = stem + ".zip"
        archive_path = local / archive_name
        sidecar = local / (stem + ".spdx.json")
        binary_name = binary + (".exe" if record["goos"] == "windows" else "")
        shutil.copyfile(source / flavor, stage / binary_name)
        (stage / binary_name).chmod(0o755)
        for name in ("LICENSE", "NOTICE"):
            shutil.copyfile(root / name, stage / name)
            (stage / name).chmod(0o644)
        (stage / (stem + "-licenses.txt")).write_text("test-only local archive identity fixture\n")
        if flavor in ("full", "runtime-cloudflared"):
            companion = stage / ("cloudflared.exe" if record["goos"] == "windows" else "cloudflared")
            companion.write_bytes(b"#!/bin/sh\nexit 0\n")
            companion.chmod(0o755)
            (stage / "cloudflared-manifest.json").write_bytes(canonical({"version":"test-only","source":"fixture"}))
        files = []
        for index, path in enumerate(sorted(stage.iterdir())):
            files.append({"SPDXID":f"SPDXRef-File-{index}", "fileName":path.name,
                          "checksums":[{"algorithm":"SHA256","checksumValue":ap.digest(path.read_bytes())}]})
        sidecar.write_bytes(canonical({"spdxVersion":"SPDX-2.3","name":binary,"files":files,
                                     "documentDescribes":[f["SPDXID"] for f in files]}))
        # Approval is based on pre-package bytes, not inventory reconstructed
        # from a potentially malicious archive.
        inventory = ap.snapshot_inventory(stage, sidecar, flavor, archive_name)
        inventory_pin = ap.digest(inventory)
        (local / "approved-inventory.json").write_bytes(inventory)
        (local / "artifact-record.json").write_bytes(artifact)
        legacy = "client" if flavor == "full" else flavor
        cmd = [str(root / "scripts/package_release_archive.sh"), "--flavor", legacy,
               "--staged-dir", str(stage), "--sbom", str(sidecar), "--archive", str(archive_path)]
        (local / "package-command.json").write_bytes(canonical(cmd))
        subprocess.run(cmd, cwd=root, check=True)
        check(ap.snapshot_inventory(stage, sidecar, flavor, archive_name) == inventory, flavor + " stage inventory unchanged")
        archive = archive_path.read_bytes()
        archive_pin = ap.digest(archive)
        (local / "SHA256SUMS.txt").write_text(f"{archive_pin}  {archive_name}\n{ap.digest(sidecar.read_bytes())}  {sidecar.name}\n")
        subprocess.run([str(root / "scripts/verify_release_archive.sh"), "--flavor", legacy,
                        "--archive", str(archive_path), "--sbom", str(sidecar),
                        "--checksums", str(local / "SHA256SUMS.txt")], cwd=root, check=True)
        check(True, flavor + " unchanged legacy packager and verifier")
        kwargs = dict(artifact_sha256=artifact_pin, inventory_sha256=inventory_pin, archive_sha256=archive_pin)
        manifest = ap.capture(archive, artifact, inventory, **kwargs)
        (local / "archive-manifest.json").write_bytes(manifest)
        check(ap.verify(manifest, ap.digest(manifest), archive, artifact, inventory, **kwargs) == manifest, flavor + " exact canonical archive identity")
        # Build a distinct ZIP encoding from the same approved files (not new
        # payload bytes), independent digest distinguishes the archive identity.
        variant = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(archive)) as original, zipfile.ZipFile(variant, "w") as z:
            for info in original.infolist():
                payload = original.read(info.filename)
                target_info = copy.copy(info)
                target_info.compress_type = zipfile.ZIP_STORED
                z.writestr(target_info, payload)
        variant_raw = variant.getvalue()
        changed = dict(kwargs, archive_sha256=ap.digest(variant_raw))
        variant_manifest = ap.capture(variant_raw, artifact, inventory, **changed)
        check(variant_manifest != manifest and json.loads(variant_manifest)["files"] == json.loads(manifest)["files"],
              flavor + " identical payload different archive identity")
        rejected(lambda: ap.verify(manifest, ap.digest(manifest), variant_raw, artifact, inventory, **changed),
                 "mismatched archive identity", flavor + " old archive manifest rejects repack")
        (local / "repack-manifest.json").write_bytes(variant_manifest)
        (local / "repack.zip").write_bytes(variant_raw)
        # Substitute a genuine binary from another flavor and re-pin archive.
        # The old approved inventory must fail even with a fresh archive hash.
        other = next(f for f in ap.BINARIES if f != flavor)
        mutated = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(archive)) as original, zipfile.ZipFile(mutated, "w") as z:
            for info in original.infolist():
                payload = (source / other).read_bytes() if info.filename == binary_name else original.read(info.filename)
                target_info = copy.copy(info)
                target_info.compress_type = zipfile.ZIP_STORED
                z.writestr(target_info, payload)
        wrong = mutated.getvalue()
        rejected(lambda: ap.capture(wrong, artifact, inventory, **dict(kwargs, archive_sha256=ap.digest(wrong))),
                 "archive member size or mode mismatch" if len((source / other).read_bytes()) != record["binary_bytes"] else "archive member digest mismatch",
                 flavor + " real wrong-flavor binary replacement")
    print("PASS all actual archive identities", flush=True)


if __name__ == "__main__":
    main()
