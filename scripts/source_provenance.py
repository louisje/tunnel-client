#!/usr/bin/env python3
"""Capture and verify a Git working-tree source inventory (not a build closure)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def paths(raw):
    return [os.fsdecode(p) for p in raw.split(b"\0") if p]


def file_mode_representable():
    """Whether this host exposes Git's POSIX executable bit on regular files."""
    return not (os.name == "nt" or sys.platform.startswith(("msys", "cygwin")))


def snapshot(root, excluded=(), release=False):
    root = Path(root).resolve()
    # Comparing --show-toplevel paths is unreliable on MSYS Git: it may
    # report the translated POSIX path for a native Windows cwd. The empty
    # prefix is a path-agnostic check that --root is the repository root.
    if git(root, "rev-parse", "--show-prefix").rstrip(b"\n"):
        raise ValueError("repository root required")
    head = git(root, "rev-parse", "HEAD").decode().strip()
    if git(root, "ls-files", "-u", "-z"):
        raise ValueError("unmerged index")
    flags = paths(git(root, "ls-files", "-v", "-z"))
    if any(not entry.startswith("H ") for entry in flags):
        raise ValueError("unsupported index flags")
    index = paths(git(root, "ls-files", "--stage", "-z"))
    if any(entry.split(" ", 1)[0] not in ("100644", "100755") for entry in index):
        raise ValueError("unsupported index entry mode")
    index_map = {}
    for entry in index:
        meta, name = entry.split("\t", 1)
        mode, oid, stage = meta.split()
        if stage != "0" or name in index_map:
            raise ValueError("unsupported index stage")
        index_map[name] = (mode, oid)
    head_map = {}
    for entry in paths(git(root, "ls-tree", "-r", "-z", head)):
        meta, name = entry.split("\t", 1)
        mode, kind, oid = meta.split()
        head_map[name] = (mode, oid)
    tracked = set(index_map)
    object_format = git(root, "rev-parse", "--show-object-format").decode().strip()
    if object_format not in ("sha1", "sha256"):
        raise ValueError("unsupported object format")
    untracked = set(paths(git(root, "ls-files", "-z", "--others", "--exclude-standard")))
    excluded = set(excluded)
    if not excluded <= untracked:
        raise ValueError("exclusions must name existing nonignored untracked files")
    mode_bits_representable = file_mode_representable()
    file_mode = "true" if mode_bits_representable else "false"
    dirty = bool(git(root, "-c", "core.fileMode="+file_mode, "status", "--porcelain=v1", "-z", "--untracked-files=all"))
    dirty = dirty or index_map != head_map or bool(untracked)
    if release and (dirty or excluded):
        raise ValueError("release source requires a clean working tree")
    entries = []
    for name in sorted(tracked | untracked, key=os.fsencode):
        p = root / name
        if p.resolve() != p or not p.is_file():
            raise ValueError("missing or unsupported source: " + name)
        if name in excluded:
            continue
        with p.open("rb") as f:
            before = os.fstat(f.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("nonregular source: " + name)
            h = hashlib.sha256()
            blob = hashlib.new(object_format)
            blob.update(f"blob {before.st_size}\0".encode())
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
                blob.update(chunk)
            after = os.fstat(f.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("source changed during capture: " + name)
        executable = bool(before.st_mode & stat.S_IXUSR)
        if name in tracked and not mode_bits_representable:
            # Windows filesystems do not reliably expose Git's POSIX executable
            # bit. The index is the mode authority there; index_map != head_map
            # above still rejects staged mode changes.
            executable = index_map[name][0] == "100755"
        if name in tracked and index_map[name] != ("100755" if executable else "100644", blob.hexdigest()):
            dirty = True
            if release:
                raise ValueError("raw source differs from index: " + name)
        entries.append({"path": name, "sha256": h.hexdigest(), "executable": executable, "tracked": name in tracked})
    return {"schemaVersion": 1, "scope": "git-visible-working-tree", "head": head,
            "dirty": dirty, "release": release, "excludedUntracked": sorted(excluded, key=os.fsencode),
            "files": entries}


def capture(root, excluded=(), release=False):
    first = snapshot(root, excluded, release)
    if first != snapshot(root, excluded, release):
        raise ValueError("source changed between inventory passes")
    return first


def canonical(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def verify_manifest(raw, actual):
    value = json.loads(raw, object_pairs_hook=unique_object)
    # Comparing canonical bytes to the independently reconstructed inventory
    # also rejects type coercion, unknown fields, path aliases and duplicate rows.
    if raw != canonical(value) or raw != canonical(actual):
        raise ValueError("noncanonical or mismatched source manifest")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["capture", "verify"])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--exclude-untracked", action="append", default=[])
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    try:
        if args.manifest.resolve().is_relative_to(args.root.resolve()):
            raise ValueError("manifest must be outside repository")
        actual = capture(args.root, args.exclude_untracked, args.release)
        if args.action == "capture":
            with args.manifest.open("xb") as f:
                f.write(canonical(actual))
        else:
            verify_manifest(args.manifest.read_bytes(), actual)
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        print(f"source provenance: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
