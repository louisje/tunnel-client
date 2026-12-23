#!/usr/bin/env python3
"""Verify the identity and checksums of a local Tunnel Preview candidate."""
import argparse
import hashlib
import json
import re
from pathlib import Path

def sha(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()

def verify(directory, source, tree, version, repo, fixture=False):
    if not re.fullmatch(r"[0-9a-f]{40}", source) or not re.fullmatch(r"[0-9a-f]{40}", tree):
        raise ValueError("invalid source identity")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-preview\.[0-9]+", version):
        raise ValueError("invalid preview version")
    if (repo / "scripts/preview-version").read_text().strip() != version:
        raise ValueError("source preview version mismatch")
    expected_names = {"tunnel-client-linux-arm64", "preview-provenance.json", "SHA256SUMS"}
    entries = list(directory.iterdir())
    if {p.name for p in entries} != expected_names or any(p.is_symlink() or not p.is_file() for p in entries):
        raise ValueError("unexpected or unsafe output entries")
    if any(p.stat().st_size > 65536 for p in entries if p.name != "tunnel-client-linux-arm64"):
        raise ValueError("metadata exceeds size limit")
    binary = directory / "tunnel-client-linux-arm64"
    provenance = directory / "preview-provenance.json"
    record = json.loads(provenance.read_text())
    expected = {"source_commit": source, "source_tree": tree, "version": version,
                "source_state": "uncommitted-fixture" if fixture else "clean-commit",
                "binary_sha256": sha(binary), "go_mod_sha256": sha(repo / "go.mod"),
                "go_sum_sha256": sha(repo / "go.sum")}
    if any(record.get(k) != v for k, v in expected.items()) or not record.get("go_version"):
        raise ValueError("provenance mismatch")
    sums = f"{sha(binary)}  {binary.name}\n{sha(provenance)}  {provenance.name}\n"
    if (directory / "SHA256SUMS").read_text() != sums:
        raise ValueError("checksum manifest mismatch")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("source")
    parser.add_argument("tree")
    parser.add_argument("version")
    parser.add_argument("repo", type=Path)
    parser.add_argument("--fixture", action="store_true")
    args = parser.parse_args()
    verify(args.directory, args.source, args.tree, args.version, args.repo, args.fixture)
    print("verify PASS")
