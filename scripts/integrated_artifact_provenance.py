"""Opt-in L6.4d exchange verifier over L6.4a/b/c; no release or live-process claim.

The caller authenticates source/build semantic approval, every pin, collector
public key, trusted Go verifier executable digest, and unique challenge. Inputs are
immutable byte snapshots. No path to offered evidence is reopened. The record
identifies an exchange, unlike the stable L6.4a binary identity. Replay is
prevented per verifier instance; cross-process freshness is caller-owned.
"""
from __future__ import annotations
from dataclasses import dataclass
import json
import os
import stat
from pathlib import Path
import struct
import subprocess
import threading

import archive_provenance as ap
import sbom_provenance as sp
from source_provenance import canonical, unique_object, verify_manifest


@dataclass(frozen=True)
class Expectation:
    flavor: str
    source_sha256: str
    build_sha256: str
    config_sha256: str
    binary_sha256: str
    challenge: str
    public_key: bytes
    artifact_sha256: str
    archive_sha256: str
    inventory_sha256: str
    archive_manifest_sha256: str
    sbom_sha256: str
    sbom_identity_sha256: str
    sbom_name: str
    license_report_sha256: str
    companion_binary_sha256: str | None = None
    companion_manifest_sha256: str | None = None

    def leaf_pins(self):
        return {k: getattr(self, k) for k in (
            "artifact_sha256", "archive_sha256", "inventory_sha256",
            "archive_manifest_sha256", "sbom_sha256", "sbom_name",
            "license_report_sha256", "companion_binary_sha256",
            "companion_manifest_sha256")}


@dataclass(frozen=True)
class Inputs:
    source: bytes
    build: bytes
    binary: bytes
    signed_config: bytes
    artifact: bytes
    archive: bytes
    inventory: bytes
    archive_manifest: bytes
    sbom: bytes
    sbom_identity: bytes


def valid_pin(value):
    return ap.valid_sha(value) and value != "0" * 64


def validate(e):
    if (type(e) is not Expectation or not isinstance(e.flavor, str) or e.flavor not in ap.BINARIES
            or type(e.public_key) is not bytes or len(e.public_key) != 32
            or not all(valid_pin(getattr(e, k)) for k in (
                "source_sha256", "build_sha256", "config_sha256", "binary_sha256",
                "challenge", "artifact_sha256", "archive_sha256", "inventory_sha256",
                "archive_manifest_sha256", "sbom_sha256", "sbom_identity_sha256",
                "license_report_sha256"))):
        raise ValueError("invalid independent authority expectation")
    ap.safe_name(e.sbom_name)
    companions = (e.companion_binary_sha256, e.companion_manifest_sha256)
    if ((e.flavor == "runtime" and companions != (None, None))
            or (e.flavor != "runtime" and not all(valid_pin(v) for v in companions))):
        raise ValueError("invalid independent companion expectation")


def bounded(raw, limit):
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        raise ValueError("invalid immutable evidence size or type")


MAX_HELPER_BYTES = 64 << 20


def helper_snapshot(path, expected):
    """Snapshot a caller-pinned local helper, never trust a path alone."""
    helper = Path(path)
    if not helper.is_absolute() or not valid_pin(expected):
        raise ValueError("absolute independently pinned verifier executable required")
    try:
        fd = os.open(helper, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_HELPER_BYTES:
                raise ValueError("invalid verifier executable type or size")
            raw = stream.read(MAX_HELPER_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError("verifier executable changed during snapshot")
    except (OSError, AttributeError, TypeError) as exc:
        raise ValueError("verifier executable snapshot unavailable") from exc
    ap.pinned(raw, expected, MAX_HELPER_BYTES)
    return raw


def execute_helper(raw, frame, args=()):
    """Linux-only sealed executable snapshot; no mutable-path fallback."""
    try:
        import fcntl
        fd = os.memfd_create("artifact-verifier", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        try:
            view = memoryview(raw)
            while view:
                n = os.write(fd, view)
                if n <= 0:
                    raise OSError("short helper write")
                view = view[n:]
            os.fchmod(fd, 0o500)
            seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS, seals)
            if fcntl.fcntl(fd, fcntl.F_GET_SEALS) & seals != seals:
                raise OSError("helper seals incomplete")
            return subprocess.run([f"/proc/self/fd/{fd}", *args], input=frame, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, check=False, pass_fds=(fd,), env={})
        finally:
            os.close(fd)
    except (OSError, AttributeError, ImportError, subprocess.SubprocessError) as exc:
        raise ValueError("sealed upstream verifier unavailable") from exc


def check_source_build(source, build):
    # Reuse canonical JSON representation. This checks the offered records'
    # grammar and cross-links, not the original Git/build environment.
    s = json.loads(source, object_pairs_hook=unique_object)
    b = json.loads(build, object_pairs_hook=unique_object)
    verify_manifest(source, s)
    verify_manifest(build, b)
    if (not isinstance(s, dict) or set(s) != {"schemaVersion", "scope", "head", "dirty",
            "release", "excludedUntracked", "files"} or not isinstance(b, dict)
            or set(b) != {"schemaVersion", "sourceSHA256", "flavor", "target", "toolchain",
                          "effective", "flags", "locks", "environmentPolicy"}
            or type(s["schemaVersion"]) is not int or s["schemaVersion"] != 1
            or type(b["schemaVersion"]) is not int or b["schemaVersion"] != 1
            or type(s["dirty"]) is not bool or type(s["release"]) is not bool
            or (s["release"] and s["dirty"]) or not isinstance(s["files"], list)
            or not isinstance(s["excludedUntracked"], list)):
        raise ValueError("invalid source/build evidence schema")
    if (not isinstance(b["toolchain"], dict)
            or set(b["toolchain"]) not in ({"version", "launcherSHA256"},
                                             {"version", "launcherSHA256", "host"})
            or b["toolchain"].get("host", "linux/arm64") not in ("linux/amd64", "linux/arm64")
            or not isinstance(b["effective"], dict)
            or not all(type(k) is str and type(v) is str for k,v in b["effective"].items())
            or not isinstance(b["locks"], dict) or set(b["locks"]) != {"go.mod", "go.sum"}
            or b["sourceSHA256"] != ap.digest(source)):
        raise ValueError("invalid source/build evidence authority")
    effective = b["effective"]
    arch_key = {"amd64": "GOAMD64", "arm64": "GOARM64"}.get(effective.get("GOARCH"))
    if arch_key is None or set(effective) != {"GOOS", "GOARCH", "CGO_ENABLED", "GOFLAGS", "GOWORK",
            "GOTOOLCHAIN", "GOENV", "GOEXPERIMENT", "GOVERSION", arch_key}:
        raise ValueError("unexpected build environment evidence")
    files = {}
    for row in s["files"]:
        if (not isinstance(row, dict) or set(row) != {"path", "sha256", "executable", "tracked"}
                or not isinstance(row["path"], str) or row["path"] in files
                or not valid_pin(row["sha256"]) or type(row["executable"]) is not bool
                or type(row["tracked"]) is not bool):
            raise ValueError("invalid source file inventory")
        files[row["path"]] = row
    excluded = s["excludedUntracked"]
    if (not all(isinstance(n, str) and n and n not in files for n in excluded)
            or len(set(excluded)) != len(excluded)
            or (not s["dirty"] and (excluded or any(not row["tracked"] for row in files.values())))):
        raise ValueError("source dirty-state or exclusion mismatch")
    for name,pin in b["locks"].items():
        if name not in files or not files[name]["tracked"] or files[name]["sha256"] != pin:
            raise ValueError("source/build lock authority mismatch")


class Verifier:
    def __init__(self, expected, trusted_helper, helper_sha256):
        validate(expected)
        self._helper = helper_snapshot(trusted_helper, helper_sha256)
        self._expected = expected
        self._lock = threading.Lock()
        self._accepted = False

    def __copy__(self):
        raise TypeError("exchange verifier cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("exchange verifier cannot be copied")

    def __reduce_ex__(self, protocol):
        raise TypeError("exchange verifier cannot be serialized")

    def _upstream(self, i):
        e = self._expected
        header = canonical(dict(SourceSHA256=e.source_sha256, Flavor=e.flavor,
                                ConfigSHA256=e.config_sha256, BuildSHA256=e.build_sha256,
                                BinarySHA256=e.binary_sha256, Challenge=e.challenge,
                                ArtifactRecordSHA256=e.artifact_sha256, PublicKey=e.public_key.hex()))
        parts = (header, i.source, i.build, i.binary, i.signed_config, i.artifact)
        frame = b"".join(struct.pack(">I", len(p)) + p for p in parts)
        result = execute_helper(self._helper, frame)
        if result.returncode != 0 or result.stdout != i.artifact:
            raise ValueError("upstream artifact authority rejected")

    def _prepare(self, i):
        e = self._expected
        if type(i) is not Inputs:
            raise ValueError("invalid evidence input")
        # Bound before parsing/framing; verify independent origin pins before
        # expensive archive inspection. Reuse the historical canonical checks.
        for raw, pin, limit in (
            (i.source, e.source_sha256, 32<<20), (i.build, e.build_sha256, 1<<20),
            (i.binary, e.binary_sha256, 256<<20), (i.artifact, e.artifact_sha256, ap.MAX_RECORD_BYTES),
            (i.sbom_identity, e.sbom_identity_sha256, sp.MAX_RECORD_BYTES)):
            ap.pinned(raw, pin, limit)
        bounded(i.signed_config, 16<<10)
        check_source_build(i.source, i.build)
        a = ap.artifact_identity(i.artifact, e.artifact_sha256)
        if (a["flavor"], a["source_sha256"], a["build_sha256"], a["config_sha256"],
                a["binary_sha256"], a["binary_bytes"]) != (
                e.flavor, e.source_sha256, e.build_sha256, e.config_sha256,
                e.binary_sha256, len(i.binary)):
            raise ValueError("cross-layer artifact authority mismatch")
        leaf = sp.verify(i.sbom_identity, e.sbom_identity_sha256, i.archive, i.artifact,
                         i.inventory, i.archive_manifest, i.sbom, **e.leaf_pins())
        s = json.loads(leaf)
        return canonical(dict(schemaVersion=1, flavor=e.flavor, challenge=e.challenge,
                              collectorKeySHA256=ap.digest(e.public_key),
                              signedConfigSHA256=ap.digest(i.signed_config),
                              sourceSHA256=e.source_sha256, buildSHA256=e.build_sha256,
                              effectiveConfigSHA256=e.config_sha256, binarySHA256=e.binary_sha256,
                              artifactRecordSHA256=e.artifact_sha256, archiveSHA256=e.archive_sha256,
                              archiveManifestSHA256=e.archive_manifest_sha256,
                              inventorySHA256=e.inventory_sha256, sbomSHA256=e.sbom_sha256,
                              sbomIdentitySHA256=e.sbom_identity_sha256,
                              licenseEvidence=s["licenseEvidence"], companionEvidence=s["companionEvidence"]))

    def _exchange(self, i, raw=None, pin=None, require_record=False):
        with self._lock:
            if self._accepted:
                raise ValueError("integrated exchange replay")
            if require_record:
                ap.pinned(raw, pin, ap.MAX_RECORD_BYTES)
            result = self._prepare(i)
            if require_record and result != raw:
                raise ValueError("noncanonical or mismatched integrated identity")
            # Last gate: actual Go verification of source/build/binary metadata
            # and signed config against independent key and challenge. Failure
            # at ANY stage leaves this exchange unconsumed.
            self._upstream(i)
            self._accepted = True
            return result

    def capture(self, i):
        return self._exchange(i)

    def verify(self, raw, pin, i):
        return self._exchange(i, raw, pin, True)
