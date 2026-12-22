import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from authority_trust_rotation import genesis, proposal, provision, rotate, validate, receipt_epochs
from authority_checkpoint_store import CheckpointStore
from rollback_authority import ZERO
from rollback_authority import sha, sign, AuthorityServer, AuthorityClient
from authority_protected_storage import restore_checkpoint, validate_database
from source_provenance import canonical
import shutil


class TrustRotationTest(unittest.TestCase):
    def test_dual_signed_rotation_and_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def keys(name):
                private, public = root / (name + ".pem"), root / (name + ".pub")
                subprocess.run(["/usr/bin/openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private)], check=True, capture_output=True)
                subprocess.run(["/usr/bin/openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)], check=True, capture_output=True)
                raw = subprocess.run(["/usr/bin/openssl", "pkey", "-pubin", "-in", str(public), "-outform", "DER"], check=True, capture_output=True).stdout[-32:]
                return private, raw
            writer, w = keys("writer")
            receipt, r = keys("receipt")
            replacement, n = keys("replacement")
            next_receipt, m = keys("next-receipt")
            registry = sha(b"rotation fixture")
            path = root / "trust.json"
            db = root / "checkpoint.sqlite"
            CheckpointStore.provision(db, registry, ZERO)
            initial = provision(path, registry, w, r)
            old = path.read_bytes()
            server = AuthorityServer(db, registry, receipt, w)
            client = AuthorityClient(registry, r, lambda raw: sign(writer, raw), server.handle)
            stale = root / "stale.sqlite"
            shutil.copy2(db, stale)
            first = sha(b"first checkpoint")
            client.advance(ZERO, first)
            msg = proposal(registry, 0, "writer", w.hex(), n.hex(), 1, first)
            with self.assertRaises(ValueError):
                rotate(path, db, registry, initial, initial, "writer", n, sign(receipt, msg), sign(replacement, msg))
            head = rotate(path, db, registry, initial, initial, "writer", n, sign(writer, msg), sign(replacement, msg))
            self.assertEqual(validate(path.read_bytes(), initial, head)[1]["writer"], n)
            with self.assertRaisesRegex(ValueError, "head pin"):
                validate(old, initial, head)
            msg = proposal(registry, 1, "receipt", r.hex(), m.hex(), 1, first)
            final = rotate(path, db, registry, initial, head, "receipt", m, sign(receipt, msg), sign(next_receipt, msg))
            self.assertEqual(validate(path.read_bytes(), initial, final)[1], {"writer": n, "receipt": m})
            msg = proposal(registry, 2, "writer", n.hex(), w.hex(), 1, first)
            with self.assertRaisesRegex(ValueError, "retired"):
                rotate(path, db, registry, initial, final, "writer", w, sign(replacement, msg), sign(writer, msg))
            with self.assertRaisesRegex(ValueError, "head pin"):
                rotate(path, db, registry, initial, head, "writer", w, b"", b"")
            self.assertEqual(sha(path.read_bytes()), final)
            self.assertEqual(receipt_epochs(path.read_bytes(), initial, final), [(0, ZERO, r), (1, first, m)])
            new_server = AuthorityServer(db, registry, next_receipt, n)
            new_client = AuthorityClient(registry, m, lambda raw: sign(replacement, raw), new_server.handle)
            old_receipt = AuthorityClient(registry, r, lambda raw: sign(replacement, raw), new_server.handle)
            with self.assertRaisesRegex(ValueError, "signature"):
                old_receipt.read()
            client.transport = new_server.handle
            with self.assertRaisesRegex(ValueError, "signature"):
                client.read()
            # A previously committed receipt is reissued under the new key.
            new_client.advance(ZERO, first)
            second = sha(b"second checkpoint")
            new_client.advance(first, second)
            req = canonical(dict(kind="read", registryID=registry, nonce=sha(b"anchor")))
            anchor = new_server.handle(canonical(dict(message=req.hex(), signature=sign(replacement, req).hex())))
            validate_database(db, registry, dict(digest=second, generation=2), m,
                              receipt_epochs(path.read_bytes(), initial, final),
                              minimum_anchor=dict(digest=first, generation=1))
            with self.assertRaisesRegex(ValueError, "anchor"):
                validate_database(db, registry, dict(digest=second, generation=2), m,
                                  receipt_epochs(path.read_bytes(), initial, final),
                                  minimum_anchor=dict(digest=sha(b"forged"), generation=1))
            backup = root / "backup.sqlite"
            shutil.copy2(db, backup)
            db.write_bytes(b"corrupt")
            with self.assertRaises(ValueError):
                restore_checkpoint(db, stale, anchor, sha(anchor), m, registry,
                                   receipt_epochs=receipt_epochs(path.read_bytes(), initial, final))
            with self.assertRaises(ValueError):
                restore_checkpoint(db, backup, anchor, sha(anchor), m, registry)
            restore_checkpoint(db, backup, anchor, sha(anchor), m, registry,
                               receipt_epochs=receipt_epochs(path.read_bytes(), initial, final))
            self.assertEqual(new_client.read(), second)



if __name__ == "__main__":
    unittest.main()
