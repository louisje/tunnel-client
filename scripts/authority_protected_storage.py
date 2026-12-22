"""Offline checkpoint repair and deployment checks for the L7 reference authority."""
from contextlib import contextmanager, closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

from rollback_authority import ZERO, decode, pin, sha, transition, verify
from source_provenance import canonical

MAX_DATABASE = 64 << 20


def protected_file(path, owner, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != owner or s.st_mode & 0o022
                or s.st_nlink != 1 or s.st_size > limit):
            raise ValueError("unprotected file")
        raw = f.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("file exceeds capacity")
        return raw



def protected_ancestors(path, owner):
    path = Path(path)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("noncanonical protected path")
    for parent in path.parents:
        s = parent.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != owner or s.st_mode & 0o022:
            raise ValueError("unprotected deployment ancestor")


def verify_deployment(root, manifest, expected_digest, owner):
    root = Path(root)
    s = root.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != owner or s.st_mode & 0o022:
        raise ValueError("unprotected deployment directory")
    if sha(manifest) != pin(expected_digest):
        raise ValueError("deployment manifest pin mismatch")
    files = decode(manifest)
    if not files or set(files) != {p.name for p in root.iterdir()}:
        raise ValueError("deployment inventory mismatch")
    for name, digest in files.items():
        if Path(name).name != name or not name.endswith(".py"):
            raise ValueError("invalid deployment entry")
        if sha(protected_file(root / name, owner, 4 << 20)) != pin(digest):
            raise ValueError("deployment digest mismatch")


@contextmanager
def storage_lock(database):
    # Both the authority and offline maintenance take this exclusive lease.
    path = Path(database).parent / "authority.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_nlink != 1 or s.st_mode & 0o077:
            raise ValueError("invalid authority lease")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def validate_database(path, registry, anchor, receipt_key, receipt_epochs=None, minimum_anchor=None):
    if Path(path).stat().st_size > MAX_DATABASE:
        raise ValueError("checkpoint exceeds capacity")
    uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        if db.execute("PRAGMA page_size").fetchone()[0] != 4096:
            raise ValueError("unsupported checkpoint page size")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("checkpoint integrity failure")
        schema = db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
        allowed = {
            "state": "CREATE TABLE state (id TEXT PRIMARY KEY, digest TEXT NOT NULL, generation INTEGER NOT NULL, retired INTEGER NOT NULL)",
            "receipts": "CREATE TABLE receipts (payload BLOB PRIMARY KEY, signature BLOB NOT NULL)",
        }
        if any(kind != "table" or name not in allowed or sql != allowed[name] for kind, name, sql in schema):
            raise ValueError("unexpected checkpoint schema")
        names = {row[1] for row in schema}
        if "state" not in names:
            raise ValueError("missing checkpoint state")
        rows = db.execute("SELECT id,digest,generation,retired FROM state").fetchall()
        if rows != [(registry, anchor["digest"], anchor["generation"], 0)]:
            raise ValueError("checkpoint anchor mismatch")
        if "receipts" in names and db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] > 4096:
            raise ValueError("checkpoint receipt capacity exceeded")
        receipts = db.execute("SELECT payload,signature FROM receipts").fetchall() if "receipts" in names else []
        if len(receipts) != anchor["generation"]:
            raise ValueError("checkpoint receipt count mismatch")
        edges = {}
        for raw, signature in receipts:
            record = decode(raw)
            before, after = pin(record["beforeSHA256"]), pin(record["afterSHA256"])
            if raw != transition(registry, before, after) or before in edges:
                raise ValueError("invalid checkpoint receipt chain")
            edges[before] = (after, raw, signature)
        epochs = receipt_epochs or [(0, ZERO, receipt_key)]
        if epochs[0][:2] != (0, ZERO) or epochs[-1][2] != receipt_key:
            raise ValueError("invalid receipt epochs")
        if any(type(g) is not int or g < 0 or g > anchor["generation"] for g, _, _ in epochs):
            raise ValueError("checkpoint predates trust rotation")
        if minimum_anchor is not None:
            if (set(minimum_anchor) != {"generation", "digest"}
                    or type(minimum_anchor["generation"]) is not int
                    or not 0 <= minimum_anchor["generation"] <= anchor["generation"]):
                raise ValueError("checkpoint is older than independent anchor")
            pin(minimum_anchor["digest"])
        head = ZERO
        for generation in range(len(receipts) + 1):
            if minimum_anchor is not None and minimum_anchor["generation"] == generation and minimum_anchor["digest"] != head:
                raise ValueError("independent checkpoint anchor mismatch")
            for boundary, digest, _ in epochs:
                if boundary == generation and head != digest:
                    raise ValueError("receipt epoch checkpoint mismatch")
            if generation == len(receipts):
                break
            if head not in edges:
                raise ValueError("broken checkpoint receipt chain")
            after, raw, signature = edges.pop(head)
            active_key = next(k for g, _, k in reversed(epochs) if g <= generation)
            verify(active_key, raw, signature)
            head = after
        if edges or head != anchor["digest"]:
            raise ValueError("checkpoint history mismatch")


def restore_checkpoint(database, backup, signed_anchor, anchor_pin, receipt_key, registry, *, receipt_epochs=None):
    """Offline repair. The latest anchor pin must come from independent custody."""
    if sha(signed_anchor) != pin(anchor_pin):
        raise ValueError("recovery anchor pin mismatch")
    frame = json.loads(signed_anchor)
    raw, signature = bytes.fromhex(frame["message"]), bytes.fromhex(frame["signature"])
    verify(receipt_key, raw, signature)
    anchor = decode(raw)
    if (set(anchor) != {"kind", "registryID", "nonce", "digest", "generation"}
            or anchor["kind"] != "checkpoint" or anchor["registryID"] != pin(registry)
            or type(anchor["generation"]) is not int or anchor["generation"] < 0):
        raise ValueError("invalid recovery anchor")
    pin(anchor["nonce"])
    pin(anchor["digest"])
    database = Path(database)
    parent = database.parent
    s = parent.stat()
    if s.st_uid != os.getuid() or s.st_mode & 0o077 or parent.resolve() != parent:
        raise ValueError("private checkpoint directory required")
    with storage_lock(database):
        if any(Path(str(database) + suffix).exists() for suffix in ("-journal", "-wal", "-shm")):
            raise ValueError("checkpoint sidecar requires operator recovery")
        raw_db = protected_file(backup, os.getuid(), MAX_DATABASE)
        fd, temp = tempfile.mkstemp(dir=parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw_db)
                f.flush()
                os.fsync(f.fileno())
            validate_database(temp, pin(registry), anchor, receipt_key, receipt_epochs)
            os.replace(temp, database)
            d = os.open(parent, os.O_DIRECTORY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
