import shutil
import ctypes
import signal
import socket
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
import os

from authority_checkpoint_store import CheckpointStore
from authority_unix_transport import request, serve
from authority_protected_storage import restore_checkpoint, verify_deployment
from rollback_authority import AuthorityClient, AuthorityServer, ZERO, sha, sign, transition
from source_provenance import canonical


class StorageRecoveryTest(unittest.TestCase):
    def test_capacity_preserves_idempotent_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "checkpoint.sqlite"
            registry = sha(b"capacity registry")
            CheckpointStore.provision(db, registry, ZERO)
            store = CheckpointStore(db, registry, lambda raw: b"s" * 64, lambda raw: True,
                                    max_receipts=1, max_pages=16384)
            first, second = sha(b"first"), sha(b"second")
            receipt = transition(registry, ZERO, first)
            self.assertEqual(store.advance(receipt), store.recover(receipt))
            with self.assertRaisesRegex(ValueError, "capacity"):
                store.advance(transition(registry, first, second))
            limited = CheckpointStore(db, registry, lambda raw: b"s" * 64, lambda raw: True,
                                      max_pages=1)
            with self.assertRaisesRegex(ValueError, "capacity"):
                limited.connect()

    def test_corruption_and_double_fault(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def keys(name):
                private, public = root / (name + ".pem"), root / (name + ".pub")
                subprocess.run(["/usr/bin/openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private)], check=True, capture_output=True)
                subprocess.run(["/usr/bin/openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)], check=True, capture_output=True)
                raw = subprocess.run(["/usr/bin/openssl", "pkey", "-pubin", "-in", str(public), "-outform", "DER"], check=True, capture_output=True).stdout[-32:]
                return private, raw
            receipt, receipt_pub = keys("receipt")
            writer, writer_pub = keys("writer")
            registry = sha(b"recovery registry")
            db = root / "checkpoint.sqlite"
            CheckpointStore.provision(db, registry, ZERO)
            server = AuthorityServer(db, registry, receipt, writer_pub)
            client = AuthorityClient(registry, receipt_pub, lambda raw: sign(writer, raw), server.handle)
            after = sha(b"journal")
            client.advance(ZERO, after)
            req = canonical(dict(kind="read", registryID=registry, nonce=sha(b"offline anchor")))
            anchor = server.handle(canonical(dict(message=req.hex(), signature=sign(writer, req).hex())))
            backup = root / "backup.sqlite"
            shutil.copy2(db, backup)
            db.write_bytes(b"corrupt database")
            damaged = db.read_bytes()
            bad = root / "bad.sqlite"
            bad.write_bytes(b"also corrupt")
            with self.assertRaises((ValueError, sqlite3.DatabaseError)):
                restore_checkpoint(db, bad, anchor, sha(anchor), receipt_pub, registry)
            self.assertEqual(db.read_bytes(), damaged)
            with self.assertRaisesRegex(ValueError, "anchor pin"):
                restore_checkpoint(db, backup, anchor, sha(b"wrong"), receipt_pub, registry)
            restore_checkpoint(db, backup, anchor, sha(anchor), receipt_pub, registry)
            self.assertEqual(client.read(), after)

    def test_authority_crash_after_commit_and_restart(self):
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0) != 0:
            raise OSError("subreaper unavailable")
        try:
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                def keys(name):
                    private, public = root / (name + ".pem"), root / (name + ".pub")
                    subprocess.run(["/usr/bin/openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private)], check=True, capture_output=True)
                    subprocess.run(["/usr/bin/openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)], check=True, capture_output=True)
                    raw = subprocess.run(["/usr/bin/openssl", "pkey", "-pubin", "-in", str(public), "-outform", "DER"], check=True, capture_output=True).stdout[-32:]
                    return private, raw
                receipt, receipt_pub = keys("receipt")
                writer, writer_pub = keys("writer")
                registry = sha(b"restart registry")
                db = root / "checkpoint.sqlite"
                CheckpointStore.provision(db, registry, ZERO)
                authority = AuthorityServer(db, registry, receipt, writer_pub)
                listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock = root / "authority.sock"
                listener.bind(str(sock))
                listener.listen()
                stop_r, stop_w = os.pipe()
                event_r, event_w = os.pipe()
                gate_r, gate_w = os.pipe()
                def start(block):
                    pid = os.fork()
                    if pid == 0:
                        def reply():
                            if block:
                                os.write(event_w, str(os.getpid()).encode() + b"\n")
                                os.read(gate_r, 1)
                            return True
                        try:
                            serve(listener, authority, os.getuid(), stop_r, reply)
                        finally:
                            os._exit(0)
                    return pid
                server = start(True)
                client = AuthorityClient(registry, receipt_pub, lambda raw: sign(writer, raw),
                                         lambda raw: request(sock, os.getuid(), raw))
                after = sha(b"committed before crash")
                caller = os.fork()
                if caller == 0:
                    try:
                        client.advance(ZERO, after)
                    except (ValueError, OSError):
                        os._exit(0)
                    os._exit(1)
                line = bytearray()
                while not line.endswith(b"\n"):
                    line.extend(os.read(event_r, 1))
                worker = int(line)
                os.kill(server, signal.SIGKILL)
                os.waitpid(server, 0)
                os.waitpid(worker, 0)
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(caller, 0)[1]), 0)
                server = start(False)
                try:
                    self.assertEqual(client.read(), after)
                    client.advance(ZERO, after)  # authenticated idempotent receipt recovery
                finally:
                    os.write(stop_w, b"S")
                    os.waitpid(server, 0)
                    listener.close()
                    for fd in (stop_r, stop_w, event_r, event_w, gate_r, gate_w):
                        os.close(fd)
        finally:
            libc.prctl(36, 0, 0, 0, 0)

    def test_deployment_pin_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            file = root / "service.py"
            file.write_bytes(b"trusted")
            manifest = canonical({file.name: sha(file.read_bytes())})
            verify_deployment(root, manifest, sha(manifest), os.getuid())
            file.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "digest"):
                verify_deployment(root, manifest, sha(manifest), os.getuid())
            file.chmod(0o666)
            with self.assertRaisesRegex(ValueError, "unprotected"):
                verify_deployment(root, manifest, sha(manifest), os.getuid())


if __name__ == "__main__":
    unittest.main()
