"""Checkpoint-bound L7 journal and bounded authenticated object storage."""
import json
import subprocess
import os
from pathlib import Path
import shutil
import stat
import tempfile

from rollback_authority import ZERO, decode, pin, sha, verify
from rollback_transaction import Transaction
from source_provenance import canonical


class ProtectedTransaction(Transaction):
    def __init__(self, root, public_key, health, *, key_sha256, authority,
                 writer_key, max_objects=8):
        super().__init__(root, public_key, health, key_sha256=key_sha256)
        s = self.root.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise ValueError("private transaction directory required")
        if (type(writer_key) is not bytes or len(writer_key) != 32
                or writer_key in (bytes(32), authority.key) or max_objects < 2):
            raise ValueError("independent writer key and capacity required")
        der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "DER"],
                             input=self.public_key, capture_output=True, check=True).stdout
        prefix = bytes.fromhex("302a300506032b6570032100")
        if len(der) != 44 or not der.startswith(prefix) or der[-32:] in (writer_key, authority.key):
            raise ValueError("distinct Ed25519 artifact authority required")
        self.authority = authority
        self.writer_key = writer_key
        self.max_objects = max_objects
        self.barrier = lambda point: None

    def atomic(self, name, raw):
        fd, temp = tempfile.mkstemp(dir=self.root)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.root / name)
            self.sync()
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def envelope(self, raw):
        item = decode(raw)
        if set(item) != {"body", "signature"}:
            raise ValueError("invalid journal envelope")
        body = bytes.fromhex(item["body"])
        verify(self.writer_key, body, bytes.fromhex(item["signature"]))
        record = decode(body)
        if (set(record) != {"version", "registryID", "previous", "state"}
                or type(record["version"]) is not int or record["version"] != 1
                or record["registryID"] != self.authority.registry):
            raise ValueError("journal identity mismatch")
        pin(record["previous"])
        state = record["state"]
        if (not isinstance(state, dict) or set(state) != {"active", "object", "generation", "pending"}
                or state["active"] not in ("current", "previous")
                or state["pending"] not in (None, "current", "previous")
                or type(state["generation"]) is not int or state["generation"] < 0):
            raise ValueError("invalid journal state")
        pin(state["object"])
        return record

    def local(self, name):
        try:
            return self.snapshot(self.root / name, 65536)
        except FileNotFoundError:
            return None

    def reconcile(self):
        committed = self.local("journal.json")
        pending = self.local("journal.pending")
        if committed is not None:
            self.envelope(committed)
        head = self.authority.read()
        local_head = sha(committed) if committed is not None else ZERO
        if pending is None:
            if head != local_head:
                raise ValueError("journal rollback or replacement detected")
            return committed
        record = self.envelope(pending)
        previous = record["previous"]
        next_head = sha(pending)
        if head == previous and local_head == previous:
            self.authority.advance(previous, next_head)
        elif head != next_head or local_head not in (previous, next_head):
            raise ValueError("journal recovery checkpoint mismatch")
        self.atomic("journal.json", pending)
        (self.root / "journal.pending").unlink()
        self.sync()
        return pending

    def state(self):
        raw = self.reconcile()
        if raw is None:
            raise ValueError("journal not initialized")
        return self.envelope(raw)["state"]

    def save(self, state):
        current = self.reconcile()
        previous = sha(current) if current is not None else ZERO
        body = canonical(dict(version=1, registryID=self.authority.registry,
                              previous=previous, state=state))
        raw = canonical(dict(body=body.hex(), signature=self.authority.sign(body).hex()))
        self.envelope(raw)
        self.atomic("journal.pending", raw)
        self.barrier("local-pending")
        self.authority.advance(previous, sha(raw))
        self.barrier("external-commit")
        self.atomic("journal.json", raw)
        self.barrier("local-commit")
        (self.root / "journal.pending").unlink()
        self.sync()

    def store(self, target):
        # Called under the writer lock during activation. No implicit eviction.
        directory = self.root / "objects"
        trash = self.root / "trash"
        if trash.exists() and (trash.is_symlink() or any(trash.iterdir())):
            raise ValueError("interrupted collection requires recovery")
        if directory.exists():
            entries = list(directory.iterdir())
            if any(not p.is_dir() or p.is_symlink() or len(p.name) != 64
                   or any(c not in "0123456789abcdef" for c in p.name) for p in entries):
                raise ValueError("unexpected object storage entry")
            if len(entries) >= self.max_objects:
                manifest = self.snapshot(self.root / (target + ".json"), 16384)
                sig = self.snapshot(self.root / (target + ".json.sig"), 64)
                identity = sha(manifest + sig)
                if not (directory / identity).is_dir():
                    raise ValueError("object capacity exhausted")
        return super().store(target)

    def collect(self, retain=()):
        # Explicit retention, serialized with activation and recovery.
        with self.lock():
            state = self.state()
            if state["pending"] is not None:
                raise ValueError("pending transaction prevents collection")
            protected = {pin(x) for x in retain} | {state["object"]}
            directory = self.root / "objects"
            # Staging directories never carry execution authority. A crash
            # before rename can leave one behind; clean only under the lock.
            for stage in directory.iterdir():
                if stage.name.startswith(".stage-"):
                    if stage.is_symlink() or not stage.is_dir():
                        raise ValueError("invalid staging entry")
                    shutil.rmtree(stage)
            entries = list(directory.iterdir())
            for p in entries:
                pin(p.name)
                if p.is_symlink() or not p.is_dir():
                    raise ValueError("unexpected object storage entry")
                manifest = decode(self.snapshot(p / "manifest", 16384))
                self.load_object(manifest["target"], p.name)
            trash = self.root / "trash"
            trash.mkdir(exist_ok=True)
            if trash.is_symlink() or not trash.is_dir():
                raise ValueError("invalid collection directory")
            def sync_dir(path):
                fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            def purge():
                for item in trash.iterdir():
                    pin(item.name)
                    if item.is_symlink() or not item.is_dir():
                        raise ValueError("invalid collection entry")
                    shutil.rmtree(item)
                sync_dir(trash)
            # Interrupted deletion is resumed before accepting new garbage.
            purge()
            removed = []
            for p in entries:
                if p.name not in protected:
                    os.rename(p, trash / p.name)
                    sync_dir(directory)
                    sync_dir(trash)
                    self.barrier("collection-detached")
                    removed.append(p.name)
            purge()
            return removed
