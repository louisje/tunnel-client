"""Opt-in local durable L6.5b artifact exchange authority.

External grant signer and collector are separate keys. The caller provisions
and protects a private local registry, independently pins registry ID, root key
and static verifier helper. No automatic creation on open; no rollback or
malicious same-UID/host protection. SQLite commit precedes evidence delivery.
"""
from dataclasses import fields
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import struct

import archive_provenance as ap
import integrated_artifact_provenance as ip
from source_provenance import canonical, unique_object

MAX_GRANT = 16 << 10
MAX_CHALLENGES = 4096
VERSION = 1


def new_challenge():
    return secrets.token_hex(32)


def grant_bytes(registry_id, expected, helper_sha256):
    ip.validate(expected)
    if not ip.valid_pin(registry_id) or not ip.valid_pin(helper_sha256):
        raise ValueError("invalid authority registry identity")
    e = dict(vars(expected))
    e["public_key"] = expected.public_key.hex()
    return canonical(dict(schemaVersion=VERSION, registryID=registry_id,
                          helperSHA256=helper_sha256, expectation=e))


def private_path(path, existing=True):
    p = Path(path)
    if not p.is_absolute() or p.parent.resolve(strict=True) != p.parent:
        raise ValueError("absolute private registry path required")
    parent = p.parent.stat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise ValueError("private registry directory required")
    if existing:
        s = p.lstat()
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                or s.st_nlink != 1 or s.st_mode & 0o077):
            raise ValueError("private regular registry required")
    return p


def root_valid(registry_id, root_key, helper_sha256):
    if (not ip.valid_pin(registry_id) or type(root_key) is not bytes or len(root_key) != 32
            or root_key == bytes(32) or not ip.valid_pin(helper_sha256)):
        raise ValueError("invalid external authority root")


def provision(path, registry_id, root_key, helper_sha256):
    """Explicit trusted provisioning, refuses an existing registry."""
    root_valid(registry_id, root_key, helper_sha256)
    p = private_path(path, existing=False)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    # On failure leave the incomplete registry for explicit operator review.
    # Never silently erase or recreate durable state.
    db=sqlite3.connect(p,isolation_level=None)
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE meta (singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL, registry_id TEXT NOT NULL, root_sha256 TEXT NOT NULL, helper_sha256 TEXT NOT NULL)")
        db.execute("CREATE TABLE grants (challenge TEXT PRIMARY KEY, grant BLOB NOT NULL, signature BLOB NOT NULL, accepted_sha256 TEXT)")
        db.execute("INSERT INTO meta VALUES (1,?,?,?,?)",
                   (VERSION,registry_id,ap.digest(root_key),helper_sha256))
        db.execute("COMMIT")
    finally:
        db.close()
    directory = os.open(p.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class Ledger:
    def __init__(self, path, registry_id, root_key, trusted_helper, helper_sha256):
        root_valid(registry_id, root_key, helper_sha256)
        try:
            self._path = private_path(path)
        except OSError as exc:
            raise ValueError("authority registry unavailable") from exc
        self._registry_id = registry_id
        self._root_key = root_key
        self._helper_path = trusted_helper
        self._helper_sha256 = helper_sha256
        self._helper = ip.helper_snapshot(trusted_helper,helper_sha256)
        db = self._connect()
        db.close()

    def _connect(self):
        db = None
        try:
            private_path(self._path)
            db = sqlite3.connect(self._path.as_uri()+"?mode=rw",uri=True,timeout=5,isolation_level=None)
            db.execute("PRAGMA synchronous=FULL")
            mode = db.execute("PRAGMA journal_mode").fetchone()
            if mode != ("delete",):
                raise ValueError("unsupported authority registry journal mode")
            rows = db.execute("SELECT singleton,version,registry_id,root_sha256,helper_sha256 FROM meta").fetchall()
            if rows != [(1,VERSION,self._registry_id,ap.digest(self._root_key),self._helper_sha256)]:
                raise ValueError("authority registry identity mismatch")
            return db
        except (OSError,sqlite3.Error,ValueError) as exc:
            if db is not None:
                db.close()
            raise ValueError("authority registry unavailable or identity mismatch") from exc

    def _authorize(self, raw, sig):
        ip.bounded(raw,MAX_GRANT)
        if type(sig) is not bytes or len(sig)!=64:
            raise ValueError("invalid external authority signature")
        grant=json.loads(raw,object_pairs_hook=unique_object)
        if (not isinstance(grant,dict) or set(grant)!={"schemaVersion","registryID","helperSHA256","expectation"}
                or type(grant["schemaVersion"]) is not int or grant["schemaVersion"]!=VERSION
                or grant["registryID"]!=self._registry_id or grant["helperSHA256"]!=self._helper_sha256
                or not isinstance(grant["expectation"],dict) or
                set(grant["expectation"])!={f.name for f in fields(ip.Expectation)}):
            raise ValueError("external authority grant identity mismatch")
        e=dict(grant["expectation"])
        try:
            e["public_key"]=bytes.fromhex(e["public_key"])
            expected=ip.Expectation(**e)
            ip.validate(expected)
        except (TypeError,ValueError) as exc:
            raise ValueError("invalid external authority expectation") from exc
        if expected.public_key==self._root_key:
            raise ValueError("collector and external authority keys must differ")
        if grant_bytes(self._registry_id,expected,self._helper_sha256)!=raw:
            raise ValueError("noncanonical external authority grant")
        frame=b"".join(struct.pack(">I",len(p))+p for p in (self._root_key,raw,sig))
        result=ip.execute_helper(self._helper,frame,("--verify-grant",))
        if result.returncode!=0 or result.stdout!=b"authority-grant-v1":
            raise ValueError("external authority signature rejected")
        return expected

    def register(self, raw, sig):
        """Register only a separately authorized grant; never overwrite."""
        expected=self._authorize(raw,sig)
        db=self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT root_sha256 FROM meta WHERE singleton=1").fetchone()!=(ap.digest(self._root_key),):
                raise ValueError("authority root changed")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_transition'").fetchone() and db.execute("SELECT 1 FROM pending_transition").fetchone():
                raise ValueError("pending transition recovery required")
            if db.execute("SELECT COUNT(*) FROM grants").fetchone()[0] >= MAX_CHALLENGES:
                raise ValueError("authority registry capacity exhausted")
            db.execute("INSERT INTO grants VALUES (?,?,?,NULL)",(expected.challenge,raw,sig))
            db.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            raise ValueError("authority challenge already registered") from exc
        except sqlite3.Error as exc:
            raise ValueError("authority registry registration failed") from exc
        finally:
            db.close()
        return expected.challenge

    def _load(self, challenge):
        if not ip.valid_pin(challenge):
            raise ValueError("invalid authority challenge")
        db=self._connect()
        try:
            row=db.execute("SELECT grant,signature,accepted_sha256 FROM grants WHERE challenge=?",(challenge,)).fetchone()
        except sqlite3.Error as exc:
            raise ValueError("authority registry read failed") from exc
        finally:
            db.close()
        if row is None:
            raise ValueError("unknown authority challenge")
        if row[2] is not None:
            raise ValueError("durable exchange replay")
        e=self._authorize(row[0],row[1])
        if e.challenge!=challenge:
            raise ValueError("authority challenge row mismatch")
        return e,row[0],row[1]

    def _consume(self, challenge, raw, sig, record):
        db=self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT root_sha256 FROM meta WHERE singleton=1").fetchone()!=(ap.digest(self._root_key),):
                raise ValueError("authority root changed")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_transition'").fetchone():
                raise ValueError("guarded acceptance required")
            cursor=db.execute("UPDATE grants SET accepted_sha256=? WHERE challenge=? AND grant=? AND signature=? AND accepted_sha256 IS NULL",
                              (ap.digest(record),challenge,raw,sig))
            if cursor.rowcount!=1:
                raise ValueError("durable exchange replay or grant replacement")
            db.execute("COMMIT")
        except sqlite3.Error as exc:
            raise ValueError("authority acceptance commit failed") from exc
        finally:
            db.close()

    def accept(self, challenge, inputs):
        """No caller-provided expectation/key/leaf pins. Return only after commit.

        Invalid evidence does not consume. Crash after commit and before delivery
        burns the challenge; no replay/redelivery. Fresh grant required.
        """
        expected,raw,sig=self._load(challenge)
        result=ip.Verifier(expected,self._helper_path,self._helper_sha256).capture(inputs)
        self._consume(challenge,raw,sig,result)
        return result

def rotate_root(ledger, generation, new_key, old_signature, new_signature):
    """Explicit legacy registry rotation; guarded registries require checkpoint migration."""
    from authority_key_generation import rotation_bytes, verify
    old=ledger._root_key
    raw=rotation_bytes(ledger._registry_id,generation,old,new_key)
    verify(ledger._helper,old,raw,old_signature,"rotation")
    verify(ledger._helper,new_key,raw,new_signature,"rotation")
    db=ledger._connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_transition'").fetchone():
            raise ValueError("guarded registry rotation requires checkpoint migration")
        apply_root_rotation(db, generation, old, new_key)
        db.execute("COMMIT")
    finally:
        db.close()


def apply_root_rotation(db, generation, old, new_key):
    """Apply a verified rotation inside the caller's writer transaction."""
    db.execute("CREATE TABLE IF NOT EXISTS root_generation (singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS root_history (key_sha256 TEXT PRIMARY KEY)")
    db.execute("INSERT OR IGNORE INTO root_generation VALUES (1,0)")
    db.execute("INSERT OR IGNORE INTO root_history VALUES (?)",(ap.digest(old),))
    if db.execute("SELECT 1 FROM root_history WHERE key_sha256=?",(ap.digest(new_key),)).fetchone():
        raise ValueError("retired root reuse rejected")
    cur=db.execute("UPDATE root_generation SET generation=generation+1 WHERE singleton=1 AND generation=?",(generation,))
    if cur.rowcount!=1:raise ValueError("root generation CAS rejected")
    cur=db.execute("UPDATE meta SET root_sha256=? WHERE singleton=1 AND root_sha256=?",(ap.digest(new_key),ap.digest(old)))
    if cur.rowcount!=1:raise ValueError("root identity CAS rejected")
    db.execute("INSERT INTO root_history VALUES (?)",(ap.digest(new_key),))
    db.execute("UPDATE grants SET accepted_sha256=? WHERE accepted_sha256 IS NULL",("revoked",))
