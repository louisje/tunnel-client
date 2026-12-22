"""Private local rehearsal; caller supplies trusted public key and health probe."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import stat
from contextlib import contextmanager

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

class Transaction:
    def __init__(self, root, public_key, health, *, key_sha256):
        self.root = Path(root)
        self.public_key = self.snapshot(Path(public_key), 16384)
        if not isinstance(key_sha256, str) or len(key_sha256) != 64 or hashlib.sha256(self.public_key).hexdigest() != key_sha256:
            raise ValueError("authority key pin mismatch")
        self.health = health

    def sync(self):
        fd = os.open(self.root, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def save(self, state):
        p = self.root / "state.next"
        with p.open("w") as f:
            json.dump(state, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(p, self.root / "state.json")
        self.sync()

    @contextmanager
    def lock(self):
        with (self.root / "lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield f

    def state(self):
        return json.loads((self.root / "state.json").read_text())

    @staticmethod
    def snapshot(path, limit):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("expected regular admission file")
            raw = stream.read(limit + 1)
        if not raw or len(raw) > limit:
            raise ValueError("invalid admission file size")
        return raw

    def verify_bundle(self, target, manifest, signature, binary):
        if target not in ("current", "previous") or len(signature) != 64:
            raise ValueError("invalid signed bundle")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name, raw in (("manifest", manifest), ("signature", signature), ("key", self.public_key)):
                (work / name).write_bytes(raw)
            subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(work / "key"),
                            "-rawin", "-in", str(work / "manifest"), "-sigfile", str(work / "signature")],
                           check=True, capture_output=True)
        if json.loads(manifest) != {"target": target, "sha256": hashlib.sha256(binary).hexdigest()}:
            raise ValueError("admission mismatch")

    def admit(self, target):
        if target not in ("current", "previous"):
            raise ValueError("invalid target")
        manifest = self.snapshot(self.root / (target + ".json"), 16384)
        signature = self.snapshot(self.root / (target + ".json.sig"), 64)
        binary = self.snapshot(self.root / target, 256 << 20)
        self.verify_bundle(target, manifest, signature, binary)
        return binary

    def store(self, target):
        manifest = self.snapshot(self.root / (target + ".json"), 16384)
        signature = self.snapshot(self.root / (target + ".json.sig"), 64)
        binary = self.snapshot(self.root / target, 256 << 20)
        self.verify_bundle(target, manifest, signature, binary)
        ident = hashlib.sha256(manifest + signature).hexdigest()
        objects = self.root / "objects"
        objects.mkdir(exist_ok=True)
        directory = objects / ident
        if directory.exists():
            self.load_object(target, ident)
            return ident
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=objects) as tmp:
            staging = Path(tmp) / "object"
            staging.mkdir()
            for name, raw in (("binary", binary), ("manifest", manifest), ("signature", signature)):
                with (staging / name).open("xb") as f:
                    f.write(raw)
                    f.flush()
                    os.fchmod(f.fileno(), 0o400)
                    os.fsync(f.fileno())
            fd = os.open(staging, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            if hasattr(self, "barrier"):
                self.barrier("object-staged")
            os.rename(staging, directory)
        fd = os.open(objects, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        self.sync()
        return ident

    def load_object(self, target, ident):
        if not isinstance(ident, str) or len(ident) != 64 or any(c not in "0123456789abcdef" for c in ident):
            raise ValueError("invalid object identity")
        directory = self.root / "objects" / ident
        manifest = self.snapshot(directory / "manifest", 16384)
        signature = self.snapshot(directory / "signature", 64)
        binary = self.snapshot(directory / "binary", 256 << 20)
        if hashlib.sha256(manifest + signature).hexdigest() != ident:
            raise ValueError("object identity mismatch")
        self.verify_bundle(target, manifest, signature, binary)
        return binary

    def probe(self, target):
        return self._probe_verified(self.admit(target))

    def _probe_verified(self, raw):
        fd = os.memfd_create("rollback-runtime", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        try:
            with os.fdopen(os.dup(fd), "wb") as stream:
                stream.write(raw)
            os.fchmod(fd, 0o500)
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW |
                        fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
            return self.health(Path(f"/proc/{os.getpid()}/fd/{fd}"))
        finally:
            os.close(fd)

    def probe_active(self):
        # The symlink is advisory. Execute the authenticated journal object only.
        with self.lock():
            state = self.state()
            if state["pending"] is not None:
                raise ValueError("pending transaction")
            raw = self.load_object(state["active"], state["object"])
            return self._probe_verified(raw)

    def switch(self, target, ident=None):
        if ident is None:
            ident = self.store(target)
        self.load_object(target, ident)
        p = self.root / "active.next"
        p.unlink(missing_ok=True)
        p.symlink_to("objects/" + ident + "/binary")
        os.replace(p, self.root / "active")
        self.sync()
        return ident

    def recover_locked(self, state):
        if state["pending"] is not None:
            raw = self.load_object(state["active"], state["object"])
            self.switch(state["active"], state["object"])
            if not self._probe_verified(raw):
                raise ValueError("recovery health failed")
            state["pending"] = None
            self.save(state)
        return state

    def recover(self):
        with self.lock():
            return self.recover_locked(self.state())

    def activate(self, target, generation, fault=None):
        with self.lock():
            state = self.recover_locked(self.state())
            if state["generation"] != generation:
                raise ValueError("stale generation")
            ident = self.store(target)
            raw = self.load_object(target, ident)
            state["pending"] = target
            self.save(state)
            if fault == "journal":
                os._exit(71)
            try:
                self.switch(target, ident)
                if fault == "switch":
                    os._exit(72)
                if not self._probe_verified(raw):
                    raise ValueError("target health failed")
            except Exception:
                self.recover_locked(state)
                raise
            state.update(active=target, object=ident, generation=generation+1, pending=None)
            self.save(state)
            if fault == "commit":
                os._exit(73)
            return state
