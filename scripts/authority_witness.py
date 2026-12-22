"""Independent checkpoint witness. Run on a separately administered host.

The witness signs fresh reads and accepts only authority-signed CAS transitions.
Its key, database, trust pins and backups must have independent custody.
"""
from contextlib import closing, contextmanager
import json
import fcntl
import stat
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess

from authority_checkpoint_store import CheckpointStore
from authority_protected_storage import protected_file, storage_lock, validate_database
from authority_trust_rotation import key, receipt_epochs, validate
from rollback_authority import ZERO, decode, pin, sha, sign, transition, verify
from source_provenance import canonical


def signed(message, private):
    return canonical(dict(message=message.hex(), signature=sign(private, message).hex()))


def unpack(frame, public):
    envelope = decode(frame)
    if set(envelope) != {"message", "signature"}:
        raise ValueError("invalid witness envelope")
    raw = bytes.fromhex(envelope["message"])
    verify(public, raw, bytes.fromhex(envelope["signature"]))
    return decode(raw)


def anchor(frame, public, registry, nonce=None):
    msg = unpack(frame, public)
    if (set(msg) != {"kind", "registryID", "nonce", "digest", "generation"}
            or msg["kind"] != "witness-anchor" or msg["registryID"] != registry
            or type(msg["generation"]) is not int or msg["generation"] < 0
            or (nonce is not None and msg["nonce"] != nonce)):
        raise ValueError("witness anchor mismatch")
    pin(msg["nonce"])
    return dict(digest=pin(msg["digest"]), generation=msg["generation"])


class Witness:
    def __init__(self, database, trust, genesis_pin, head_pin, private, public, minimum_anchor=None, witness_epochs=None):
        self.registry, keys = validate(trust, genesis_pin, head_pin)
        self.epochs = receipt_epochs(trust, genesis_pin, head_pin)
        record = decode(trust)
        historical = {key(record["writer"]), key(record["receipt"])}
        historical.update(key(x["new"]) for x in record["rotations"])
        if "recovery" in record:
            historical.add(key(record["recovery"]))
        if len(public) != 32 or public == bytes(32) or public in historical:
            raise ValueError("independent witness key required")
        der = subprocess.run(["/usr/bin/openssl", "pkey", "-in", str(private), "-pubout",
                              "-outform", "DER"], check=True, capture_output=True).stdout
        if der != bytes.fromhex("302a300506032b6570032100") + public:
            raise ValueError("witness credential mismatch")
        self.path, self.private, self.public = Path(database), private, public
        self.trust, self.genesis_pin, self.head_pin = trust, genesis_pin, head_pin
        self.minimum_anchor = minimum_anchor
        self.witness_epochs = witness_epochs

    def state(self):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT digest,generation,retired FROM state WHERE id=?",
                             (self.registry,)).fetchone()
            if not row or row[2]:
                raise ValueError("witness unavailable")
            return pin(row[0]), row[1]

    def handle(self, request):
        msg = decode(request)
        with storage_lock(self.path):
            digest, generation = self.state()
            validate_database(self.path, self.registry, dict(digest=digest, generation=generation),
                              self.public, self.witness_epochs, minimum_anchor=self.minimum_anchor)
            if set(msg) == {"kind", "registryID", "nonce"} and msg["kind"] == "read":
                if msg["registryID"] != self.registry:
                    raise ValueError("witness registry mismatch")
                return signed(canonical(dict(kind="witness-anchor", registryID=self.registry,
                                             nonce=pin(msg["nonce"]), digest=digest,
                                             generation=generation)), self.private)
            if set(msg) != {"kind", "transition", "signature"} or msg["kind"] != "observe":
                raise ValueError("invalid witness request")
            raw = bytes.fromhex(msg["transition"])
            record = decode(raw)
            before, after = pin(record["beforeSHA256"]), pin(record["afterSHA256"])
            if before != digest or raw != transition(self.registry, before, after):
                raise ValueError("witness CAS rejected")
            authority_key = next(k for g, _, k in reversed(self.epochs) if g <= generation)
            verify(authority_key, raw, bytes.fromhex(msg["signature"]))
            store = CheckpointStore(self.path, self.registry, lambda r: sign(self.private, r),
                                    lambda r: r == raw, max_receipts=4096, max_pages=16384)
            store.advance(raw)
            return signed(canonical(dict(kind="witness-observed", registryID=self.registry,
                                         digest=after, generation=generation + 1)), self.private)


class WitnessClient:
    def __init__(self, registry, public, transport):
        self.registry, self.public, self.transport = pin(registry), public, transport
        if len(public) != 32 or public == bytes(32):
            raise ValueError("witness key required")

    def read_frame(self):
        nonce = secrets.token_hex(32)
        frame = self.transport(canonical(dict(kind="read", registryID=self.registry, nonce=nonce)))
        anchor(frame, self.public, self.registry, nonce)
        return frame

    def read(self):
        return anchor(self.read_frame(), self.public, self.registry)

    def observe(self, raw, signature):
        response = unpack(self.transport(canonical(dict(kind="observe", transition=raw.hex(),
                                                       signature=signature.hex()))), self.public)
        record = decode(raw)
        if (set(response) != {"kind", "registryID", "digest", "generation"}
                or response["kind"] != "witness-observed" or response["registryID"] != self.registry
                or response["digest"] != record["afterSHA256"]):
            raise ValueError("witness response mismatch")




@contextmanager
def exchange_lock(database):
    path = Path(database).parent / "authority-exchange.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077 or s.st_nlink != 1:
            raise ValueError("invalid exchange lease")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)

def sync_witness(database, registry, receipt_key, epochs, witness):
    """Reconcile a locally committed but not yet witnessed transition, under a lease."""
    lock = Path(database).parent / "witness-sync.lock"
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077 or s.st_nlink != 1:
            raise ValueError("invalid witness lease")
        fcntl.flock(fd, fcntl.LOCK_EX)
        remote = witness.read()
        with closing(sqlite3.connect(Path(database).as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT digest,generation,retired FROM state WHERE id=?", (registry,)).fetchone()
            if not row or row[2]:
                raise ValueError("checkpoint unavailable")
            local = dict(digest=row[0], generation=row[1])
            validate_database(database, registry, local, receipt_key, epochs, minimum_anchor=remote)
            if local == remote:
                return
            receipts = db.execute("SELECT payload,signature FROM receipts").fetchall()
        edges = {decode(raw)["beforeSHA256"]: (raw, sig) for raw, sig in receipts}
        head = remote["digest"]
        for _ in range(remote["generation"], local["generation"]):
            if head not in edges:
                raise ValueError("witness history unavailable")
            raw, sig = edges[head]
            witness.observe(raw, sig)
            head = decode(raw)["afterSHA256"]
        if witness.read() != local:
            raise ValueError("witness synchronization failed")
    finally:
        os.close(fd)

def ssh_transport(host, known_hosts, identity, executable="/usr/bin/ssh", *, port=None, username="tunnel-witness"):
    return _ssh_transport(host, known_hosts, identity, executable, port, username, 16384)


def _ssh_transport(host, known_hosts, identity, executable, port, username, limit):
    import re
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host):
        raise ValueError("invalid witness host")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", username):
        raise ValueError("invalid witness user")
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        raise ValueError("invalid witness port")
    def send(raw):
        if len(raw) > limit:
            raise ValueError("SSH request too large")
        # The remote account must enforce a forced command for this key.
        args = [executable, "-T", "-F", "/dev/null", "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "IdentitiesOnly=yes",
                "-o", "UserKnownHostsFile=" + str(known_hosts),
                "-o", "GlobalKnownHostsFile=/dev/null", "-i", str(identity),
                *([] if port is None else ["-p", str(port)]), username + "@" + host]
        # Reuse the existing request budget for startup and worker exchanges.
        import selectors
        import time
        from authority_unix_transport import REQUEST_SECONDS
        deadline = time.monotonic() + REQUEST_SECONDS
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            response, sent = bytearray(), 0
            try:
                os.set_blocking(proc.stdin.fileno(), False)
                os.set_blocking(proc.stdout.fileno(), False)
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdin, selectors.EVENT_WRITE)
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while selector.get_map():
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise ValueError("witness transport deadline exceeded")
                        for event, _ in selector.select(remaining):
                            stream = event.fileobj
                            if stream is proc.stdin:
                                try:
                                    sent += os.write(stream.fileno(), raw[sent:])
                                except BrokenPipeError:
                                    raise ValueError("witness transport failed") from None
                                if sent == len(raw):
                                    selector.unregister(stream)
                                    stream.close()
                            else:
                                chunk = os.read(stream.fileno(), limit + 1 - len(response))
                                if not chunk:
                                    selector.unregister(stream)
                                    stream.close()
                                else:
                                    response.extend(chunk)
                                    if len(response) > limit:
                                        raise ValueError("witness response too large")
                if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                    raise ValueError("witness transport failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        return bytes(response)
    return send
