"""Opt-in local ZIP identity verification, layered over release provenance.

The caller independently verifies and pins the L6.4a record, the approved
pre-package inventory (including the sidecar), and exact archive bytes.
This module never extracts entries or establishes an external trust anchor.
"""
import hashlib
import io
import json
import re
import stat
import zipfile
import zlib
from pathlib import Path

from source_provenance import canonical, unique_object

MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_MEMBER_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_SBOM_BYTES = 64 * 1024 * 1024
MAX_RECORD_BYTES = 16 * 1024
MAX_INVENTORY_BYTES = 1024 * 1024
CHUNK = 1024 * 1024
BINARIES = {"full": "tunnel-client", "runtime": "tunnel-client-runtime",
            "runtime-cloudflared": "tunnel-client-runtime-cloudflared"}
TARGETS = {"full": "./cmd/client", "runtime": "./cmd/client-runtime",
           "runtime-cloudflared": "./cmd/client-runtime-cloudflared"}
ARTIFACT_KEYS = ("schema", "flavor", "target", "source_sha256", "source_head",
                 "source_dirty", "build_sha256", "config_sha256", "binary_sha256",
                 "binary_bytes", "go_version", "goos", "goarch", "architecture_level")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def fail(reason):
    raise ValueError(reason)


def pinned(raw, expected, limit):
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        fail("invalid evidence size or type")
    if not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected) or digest(raw) != expected:
        fail("independent digest mismatch")


def valid_sha(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def safe_name(name):
    # Release contract is ASCII root files only. Reject Windows aliases even on Unix.
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}", name)
            or name.endswith(".") or name.split(".")[0].upper() in
            {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}):
        fail("unsafe member name")
    return name


def artifact_identity(raw, pin):
    pinned(raw, pin, MAX_RECORD_BYTES)
    record = json.loads(raw, object_pairs_hook=unique_object)
    if (not isinstance(record, dict) or tuple(record) != ARTIFACT_KEYS
            or json.dumps(record, separators=(",", ":"), ensure_ascii=True).encode() != raw
            or type(record["schema"]) is not int or record["schema"] != 1
            or not isinstance(record["flavor"], str) or record["flavor"] not in BINARIES or record["target"] != TARGETS[record["flavor"]]
            or record["goos"] not in ("linux", "darwin", "windows")
            or record["goarch"] not in ("amd64", "arm64")
            or not isinstance(record["go_version"], str) or not re.fullmatch(r"go[0-9]+\.[0-9]+\.[0-9]+", record["go_version"])
            or not isinstance(record["architecture_level"], str) or not re.fullmatch(r"[A-Za-z0-9.,_-]+", record["architecture_level"])
            or not isinstance(record["source_head"], str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", record["source_head"])
            or type(record["source_dirty"]) is not bool
            or type(record["binary_bytes"]) is not int or not 0 < record["binary_bytes"] <= 256 * 1024 * 1024
            or not all(valid_sha(record[k]) for k in ("source_sha256", "build_sha256", "config_sha256", "binary_sha256"))):
        fail("invalid canonical artifact identity")
    return record


def required_names(record, archive_name):
    name = BINARIES[record["flavor"]]
    safe_name(archive_name)
    suffix = "-" + record["goos"] + "-" + record["goarch"] + ".zip"
    if not archive_name.startswith(name + "-") or not archive_name.endswith(suffix):
        fail("archive flavor/platform mismatch")
    stem = archive_name[:-4]
    # Prevent narrow runtime name prefix from accepting a cloudflared stem.
    version = stem[len(name)+1: -len(suffix[:-4])]
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:[-.][A-Za-z0-9.-]+)?", version):
        fail("invalid archive release stem")
    ext = ".exe" if record["goos"] == "windows" else ""
    binary = name + ext
    required = {"LICENSE", "NOTICE", binary, stem + "-licenses.txt", stem + ".spdx.json"}
    if record["flavor"] in ("full", "runtime-cloudflared"):
        required.update({"cloudflared" + ext, "cloudflared-manifest.json"})
    return binary, required


def approved_inventory(raw, pin, record):
    pinned(raw, pin, MAX_INVENTORY_BYTES)
    inventory = json.loads(raw, object_pairs_hook=unique_object)
    if (not isinstance(inventory, dict) or set(inventory) != {"schemaVersion", "flavor", "archiveName", "files"}
            or type(inventory["schemaVersion"]) is not int or inventory["schemaVersion"] != 1
            or inventory["flavor"] != record["flavor"] or not isinstance(inventory["files"], list)
            or canonical(inventory) != raw):
        fail("invalid canonical approved inventory")
    binary, required = required_names(record, inventory["archiveName"])
    files = {}
    total = 0
    for row in inventory["files"]:
        if (not isinstance(row, dict) or set(row) != {"name", "size", "mode", "sha256"}
                or type(row["size"]) is not int or not 0 <= row["size"] <= MAX_MEMBER_BYTES
                or type(row["mode"]) is not int or not 0 <= row["mode"] <= 0o777
                or not valid_sha(row["sha256"])):
            fail("invalid approved inventory entry")
        name = safe_name(row["name"])
        if name in files or name.endswith(".spdx.json") and row["size"] > MAX_SBOM_BYTES:
            fail("duplicate or oversized approved inventory entry")
        files[name] = row
        total += row["size"]
    if list(files) != sorted(files) or set(files) != required or total > MAX_TOTAL_BYTES:
        fail("approved inventory does not match release allowlist")
    item = files[binary]
    if (item["sha256"] != record["binary_sha256"] or item["size"] != record["binary_bytes"]
            or record["goos"] != "windows" and not item["mode"] & 0o111):
        fail("approved binary does not match artifact identity")
    return inventory, files, binary


def snapshot_inventory(stage, sidecar, flavor, archive_name):
    """Fixture/collector helper: snapshot trusted staged files, not ZIP contents.

    Caller must independently approve this inventory and protect staging from
    concurrent writers. This double-stat check is not an immutable mount.
    """
    paths = list(Path(stage).iterdir()) + [Path(sidecar)]
    rows = []
    for path in sorted(paths, key=lambda p: p.name):
        name = safe_name(path.name)
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_MEMBER_BYTES or stat.S_IMODE(before.st_mode) > 0o777:
            fail("invalid staged entry")
        h = hashlib.sha256()
        length = 0
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK), b""):
                length += len(chunk)
                if length > before.st_size:
                    fail("staged entry changed")
                h.update(chunk)
        after = path.lstat()
        # atime can change on read; compare metadata relevant to identity.
        if (before.st_dev, before.st_ino, before.st_mode, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_dev, after.st_ino, after.st_mode, after.st_size, after.st_mtime_ns, after.st_ctime_ns) or length != before.st_size:
            fail("staged entry changed")
        rows.append({"name": name, "size": length, "mode": stat.S_IMODE(before.st_mode), "sha256": h.hexdigest()})
    if len({r["name"] for r in rows}) != len(rows):
        fail("duplicate staged entry")
    return canonical({"schemaVersion": 1, "flavor": flavor, "archiveName": archive_name, "files": rows})


def inspect_archive(archive, files):
    observed = []
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            infos = zipped.infolist()
            names = set()
            folded = set()
            total = 0
            for info in infos:
                name = safe_name(info.orig_filename)
                if name != info.filename or name in names or name.casefold() in folded:
                    fail("duplicate or aliased archive member")
                names.add(name)
                folded.add(name.casefold())
                mode = info.external_attr >> 16
                if info.create_system != 3 or stat.S_IFMT(mode) != stat.S_IFREG or stat.S_IMODE(mode) > 0o777 or info.is_dir() or info.external_attr & 0x10:
                    fail("archive member is not an explicit regular file")
                if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    fail("unsupported archive member encoding")
                if not 0 <= info.file_size <= MAX_MEMBER_BYTES or (name.endswith(".spdx.json") and info.file_size > MAX_SBOM_BYTES):
                    fail("archive member size limit exceeded")
                total += info.file_size
                if total > MAX_TOTAL_BYTES:
                    fail("archive total size limit exceeded")
            if names != set(files):
                fail("archive missing or unexpected member")
            for info in sorted(infos, key=lambda i: i.filename):
                expected = files[info.filename]
                mode = stat.S_IMODE(info.external_attr >> 16)
                if info.file_size != expected["size"] or mode != expected["mode"]:
                    fail("archive member size or mode mismatch")
                h = hashlib.sha256()
                length = 0
                with zipped.open(info) as stream:
                    for chunk in iter(lambda: stream.read(CHUNK), b""):
                        length += len(chunk)
                        if length > info.file_size or length > MAX_MEMBER_BYTES:
                            fail("archive member expanded beyond declared size")
                        h.update(chunk)
                row = {"name": info.filename, "size": length, "mode": mode, "sha256": h.hexdigest()}
                if row != expected:
                    fail("archive member digest mismatch")
                observed.append(row)
    except (OSError, RuntimeError, zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error) as exc:
        raise ValueError("invalid archive encoding") from exc
    return observed


def capture(archive, artifact, inventory, *, archive_sha256, artifact_sha256, inventory_sha256):
    """Reconstruct identity from immutable inputs and independent pins."""
    pinned(archive, archive_sha256, MAX_ARCHIVE_BYTES)
    record = artifact_identity(artifact, artifact_sha256)
    approved, files, binary = approved_inventory(inventory, inventory_sha256, record)
    observed = inspect_archive(archive, files)
    return canonical({"schemaVersion": 1, "flavor": record["flavor"], "archiveName": approved["archiveName"],
                      "archiveSHA256": archive_sha256, "archiveBytes": len(archive),
                      "artifactRecordSHA256": artifact_sha256, "inventorySHA256": inventory_sha256,
                      "binaryName": binary, "binarySHA256": record["binary_sha256"], "files": observed})


def verify(raw, manifest_sha256, archive, artifact, inventory, **pins):
    pinned(raw, manifest_sha256, MAX_INVENTORY_BYTES)
    reconstructed = capture(archive, artifact, inventory, **pins)
    if raw != reconstructed:
        fail("noncanonical or mismatched archive identity")
    return reconstructed
