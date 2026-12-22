import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from authority_checkpoint_store import CheckpointStore
from protected_rollback import ProtectedTransaction
from rollback_authority import AuthorityClient, ZERO, sha, sign
from rollback_transaction import digest
from source_provenance import canonical


class ProtectedRollbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "client"
        self.root.mkdir(mode=0o700)
        self.remote = base / "authority"
        self.remote.mkdir(mode=0o700)
        def run(*args):
            return subprocess.run(args, check=True, capture_output=True).stdout
        def keys(name, directory):
            private, public = directory / (name + ".pem"), directory / (name + ".pub")
            run("openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private))
            run("openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public))
            raw = run("openssl", "pkey", "-pubin", "-in", str(public), "-outform", "DER")[-32:]
            return private, public, raw
        artifact, self.pub, _ = keys("artifact", self.remote)
        writer, _, self.writer = keys("writer", self.remote)
        receipt, _, receipt_key = keys("receipt", self.remote)
        self.registry = sha(b"isolated L7 test registry")
        db = self.remote / "checkpoint.sqlite"
        CheckpointStore.provision(db, self.registry, ZERO)
        config = self.remote / "config.json"
        config.write_bytes(canonical(dict(database=str(db), registryID=self.registry,
                             receiptPrivateKey=str(receipt), writerPublicKey=self.writer.hex())))
        def transport(request):
            return subprocess.run([sys.executable, str(Path(__file__).with_name("rollback_authority.py")),
                                   str(config)], input=request, capture_output=True, check=True).stdout
        self.client = AuthorityClient(self.registry, receipt_key, lambda raw: sign(writer, raw), transport)
        for target in ("current", "previous"):
            binary = self.root / target
            binary.write_bytes(("isolated fixture " + target).encode())
            manifest = self.root / (target + ".json")
            raw = canonical(dict(target=target, sha256=digest(binary)))
            manifest.write_bytes(raw)
            Path(str(manifest) + ".sig").write_bytes(sign(artifact, raw))
        self.t = ProtectedTransaction(self.root, self.pub, lambda path: bool(path.read_bytes()),
                                      key_sha256=digest(self.pub), authority=self.client,
                                      writer_key=self.writer, max_objects=2)
        with self.t.lock():
            ident = self.t.switch("current")
            self.t.save(dict(active="current", object=ident, generation=0, pending=None))

    def test_checkpoint_replay_and_signature_substitution(self):
        old = (self.root / "journal.json").read_bytes()
        self.t.activate("previous", 0)
        current = (self.root / "journal.json").read_bytes()
        (self.root / "journal.json").write_bytes(old)
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.t.recover()
        (self.root / "journal.json").write_bytes(current)
        original_transport = self.client.transport
        def substitute(request):
            response = json.loads(original_transport(request))
            response["signature"] = "00" * 64
            return canonical(response)
        self.client.transport = substitute
        with self.assertRaisesRegex(ValueError, "signature"):
            self.t.recover()
        self.client.transport = original_transport
        envelope = json.loads(current)
        envelope["signature"] = "00" * 64
        (self.root / "journal.json").write_bytes(canonical(envelope))
        with self.assertRaisesRegex(ValueError, "signature"):
            self.t.recover()

    def test_external_cas_and_nonce_replay(self):
        before = self.client.read()
        children = []
        read, write = os.pipe()
        for name in ("a", "b"):
            pid = os.fork()
            if pid == 0:
                os.close(write)
                os.read(read, 1)
                try:
                    self.client.advance(before, sha(name.encode()))
                except subprocess.CalledProcessError:
                    os._exit(2)
                except Exception:
                    os._exit(99)
                os._exit(0)
            children.append(pid)
        os.close(read)
        os.write(write, b"RR")
        os.close(write)
        self.assertEqual(sorted(os.waitstatus_to_exitcode(os.waitpid(p, 0)[1])
                                for p in children), [0, 2])
        original = self.client.transport
        saved = []
        def capture(request):
            response = original(request)
            saved.append(response)
            return response
        self.client.transport = capture
        self.client.read()
        self.client.transport = lambda request: saved[0]
        with self.assertRaisesRegex(ValueError, "response mismatch"):
            self.client.read()

    def test_staging_crash(self):
        pid = os.fork()
        if pid == 0:
            self.t.barrier = lambda p: os._exit(76) if p == "object-staged" else None
            self.t.activate("previous", 0)
            os._exit(99)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 76)
        with self.assertRaisesRegex(ValueError, "unexpected object"):
            self.t.activate("previous", 0)
        self.t.collect()
        self.assertEqual(self.t.activate("previous", 0)["generation"], 1)

    def test_collection_crash(self):
        self.t.activate("previous", 0)
        pid = os.fork()
        if pid == 0:
            self.t.barrier = lambda p: os._exit(75) if p == "collection-detached" else None
            self.t.collect()
            os._exit(99)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 75)
        with self.assertRaisesRegex(ValueError, "collection"):
            self.t.activate("current", 1)
        self.t.collect()
        self.assertEqual(list((self.root / "trash").iterdir()), [])
        self.assertTrue(self.t.probe_active())

    def test_crash_boundaries(self):
        for point in ("local-pending", "external-commit", "local-commit"):
            state = self.t.state()
            target = "previous" if state["active"] == "current" else "current"
            pid = os.fork()
            if pid == 0:
                self.t.barrier = lambda p: os._exit(74) if p == point else None
                self.t.activate(target, state["generation"])
                os._exit(99)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 74)
            recovered = self.t.recover()
            self.assertIsNone(recovered["pending"])
            self.assertEqual(self.client.read(), sha((self.root / "journal.json").read_bytes()))
            self.assertTrue(self.t.probe_active())

    def test_cas_race_and_collection(self):
        children = []
        with self.t.lock() as held:
            for _ in range(2):
                r, w = os.pipe()
                pid = os.fork()
                if pid == 0:
                    os.close(r)
                    os.close(held.fileno())
                    os.write(w, b"R")
                    os.close(w)
                    try:
                        self.t.activate("previous", 0)
                    except ValueError as exc:
                        os._exit(2 if "stale generation" in str(exc) else 99)
                    os._exit(0)
                os.close(w)
                self.assertEqual(os.read(r, 1), b"R")
                os.close(r)
                children.append(pid)
        self.assertEqual(sorted(os.waitstatus_to_exitcode(os.waitpid(p, 0)[1])
                                for p in children), [0, 2])
        old = next(p for p in (self.root / "objects").iterdir()
                   if p.name != self.t.state()["object"])
        binary = old / "binary"
        raw = binary.read_bytes()
        binary.chmod(0o600)
        binary.write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError, "admission mismatch"):
            self.t.collect()
        binary.write_bytes(raw)
        binary.chmod(0o400)
        self.assertEqual(self.t.collect(), [old.name])
        self.assertTrue(self.t.probe_active())


if __name__ == "__main__":
    unittest.main()
