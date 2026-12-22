"""L7 reference authority transport. Run the server under a separate protected principal.

CheckpointStore provides durable CAS. The server's receipt key and database
must be outside the rollback client's write domain. Transport is replaceable.
"""
import hashlib
import json
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import tempfile
from contextlib import closing

from authority_checkpoint_store import CheckpointStore
from source_provenance import canonical, unique_object

ZERO = hashlib.sha256(b"L7 checkpoint genesis v1").hexdigest()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pin(value):
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("invalid digest")
    return value


def decode(raw):
    if len(raw) > 16384:
        raise ValueError("authority message too large")
    obj = json.loads(raw, object_pairs_hook=unique_object)
    if canonical(obj) != raw:
        raise ValueError("noncanonical authority message")
    return obj


from authority_ed25519 import sign, verify


def transition(registry, before, after):
    return canonical(dict(schemaVersion=1, registryID=pin(registry),
                          challenge=sha(bytes.fromhex(pin(before)) + bytes.fromhex(pin(after))),
                          recordSHA256=after, beforeSHA256=before, afterSHA256=after))


class AuthorityServer:
    """Host-side adapter around L6.5 CheckpointStore. Keys never enter the client."""
    def __init__(self, path, registry, receipt_private, writer_key, *, witness=None, receipt_key=None, epochs=None):
        self.path = Path(path)
        self.registry = pin(registry)
        self.key = receipt_private
        self.writer_key = writer_key
        self.witness, self.receipt_key, self.epochs = witness, receipt_key, epochs

    def handle(self, request):
        if self.witness is None:
            return self._handle(request)
        # Authenticate before network access and serialize local/witness commits.
        envelope = decode(request)
        verify(self.writer_key, bytes.fromhex(envelope["message"]), bytes.fromhex(envelope["signature"]))
        from authority_witness import exchange_lock, sync_witness
        with exchange_lock(self.path):
            sync_witness(self.path, self.registry, self.receipt_key, self.epochs, self.witness)
            result = self._handle(request)
            sync_witness(self.path, self.registry, self.receipt_key, self.epochs, self.witness)
            return result

    def _handle(self, request):
        if len(request) > 40000:
            raise ValueError("request too large")
        req = json.loads(request, object_pairs_hook=unique_object)
        if set(req) != {"message", "signature"}:
            raise ValueError("invalid request")
        raw, sig = bytes.fromhex(req["message"]), bytes.fromhex(req["signature"])
        verify(self.writer_key, raw, sig)
        msg = decode(raw)
        if msg.get("registryID") != self.registry:
            raise ValueError("registry mismatch")
        store = CheckpointStore(self.path, self.registry, lambda r: sign(self.key, r),
                                lambda r: r == raw, max_receipts=4096, max_pages=16384)
        if set(msg) == {"kind", "registryID", "nonce"} and msg["kind"] == "read":
            nonce = pin(msg["nonce"])
            with closing(store.connect()) as db:
                row = db.execute("SELECT digest,generation,retired FROM state WHERE id=?",
                                 (self.registry,)).fetchone()
            if not row or row[2]:
                raise ValueError("checkpoint unavailable")
            response = canonical(dict(kind="checkpoint", registryID=self.registry, nonce=nonce,
                                      digest=pin(row[0]), generation=row[1]))
            signature = sign(self.key, response)
        else:
            # Exact canonical transition is separately authorized by the writer.
            if raw != transition(self.registry, msg["beforeSHA256"], msg["afterSHA256"]):
                raise ValueError("invalid transition")
            try:
                signature = store.advance(raw)
            except ValueError:
                store.recover(raw)
                # Reissue only the still-current authenticated transition under
                # the current receipt key after an authorized offline rotation.
                signature = sign(self.key, raw)
            response = raw
        return canonical(dict(message=response.hex(), signature=signature.hex()))


class AuthorityClient:
    """Transport and writer signer are injected trusted capabilities."""
    def __init__(self, registry, receipt_key, writer_sign, transport):
        self.registry = pin(registry)
        if len(receipt_key) != 32 or receipt_key == bytes(32):
            raise ValueError("independent receipt key required")
        self.key = receipt_key
        self.sign = writer_sign
        self.transport = transport

    def call(self, raw):
        request = canonical(dict(message=raw.hex(), signature=self.sign(raw).hex()))
        reply = json.loads(self.transport(request), object_pairs_hook=unique_object)
        message, signature = bytes.fromhex(reply["message"]), bytes.fromhex(reply["signature"])
        verify(self.key, message, signature)
        return message

    def read(self):
        nonce = secrets.token_hex(32)
        msg = decode(self.call(canonical(dict(kind="read", registryID=self.registry, nonce=nonce))))
        if (set(msg) != {"kind", "registryID", "nonce", "digest", "generation"}
                or msg["kind"] != "checkpoint" or msg["registryID"] != self.registry
                or msg["nonce"] != nonce or type(msg["generation"]) is not int or msg["generation"] < 0):
            raise ValueError("checkpoint response mismatch")
        return pin(msg["digest"])

    def advance(self, before, after):
        raw = transition(self.registry, before, after)
        if self.call(raw) != raw:
            raise ValueError("receipt mismatch")


def main():
    # This process belongs on the independent authority host. Provisioning is
    # explicit and performed by the operator with CheckpointStore.provision.
    config = json.loads(Path(sys.argv[1]).read_text())
    server = AuthorityServer(config["database"], config["registryID"],
                             config["receiptPrivateKey"], bytes.fromhex(config["writerPublicKey"]))
    request = sys.stdin.buffer.read(40001)
    from authority_protected_storage import storage_lock
    with storage_lock(server.path):
        sys.stdout.buffer.write(server.handle(request))


if __name__ == "__main__":
    main()
