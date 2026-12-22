"""Final writer-CAS and committed receipt delivery fixtures."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from archive_provenance import digest
from authority_checkpoint_store import CheckpointStore
from authority_key_generation import KeyGeneration
from authority_lifecycle import snapshot
import external_artifact_authority as ea
from guarded_root_migration_test import Fixture, RID
from source_provenance import canonical


class FinalAcceptanceTest(unittest.TestCase):
    def setup_fixture(self, directory):
        binaries = Path(Path("/tmp/tunnel-l65c-final.latest").read_text().strip())
        fixture = Fixture(Path(directory), binaries)
        ea.provision(fixture.local, RID, fixture.keys["root"], fixture.pin)
        before = digest(snapshot(fixture.ledger("root")))
        CheckpointStore.provision(fixture.external, RID, before)
        KeyGeneration(fixture.store(), fixture.helper, fixture.pin).initialize(fixture.keys["root"])
        return fixture, binaries, before

    def test_sql_cas_loser_executes_update(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, _, before = self.setup_fixture(directory)
            barrier = threading.Barrier(2)

            def attempt(label):
                store = fixture.store()
                connect = store.connect
                counts = []

                class InstrumentedConnection:
                    def __init__(self):
                        self.db = connect()

                    def execute(self, sql, *args):
                        if sql == "BEGIN IMMEDIATE":
                            barrier.wait()
                        cursor = self.db.execute(sql, *args)
                        if sql.startswith("UPDATE state SET digest="):
                            counts.append(cursor.rowcount)
                        return cursor

                    def close(self):
                        self.db.close()

                store.connect = InstrumentedConnection
                receipt = canonical(dict(schemaVersion=1, registryID=RID,
                                         challenge=digest(b"challenge" + label),
                                         recordSHA256=digest(b"record" + label),
                                         beforeSHA256=before, afterSHA256=digest(label)))
                generation, signature = fixture.auth(receipt)
                try:
                    store.advance(receipt, generation=generation, signature=signature)
                except ValueError as exc:
                    self.assertRegex(str(exc), "checkpoint CAS rejected")
                return counts

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(attempt, (b"first", b"second"))), [[0], [1]])

    def test_lost_reply_after_final_local_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, binaries, _ = self.setup_fixture(directory)
            staged = json.loads(fixture.stage(fixture.ledger("root")))
            worker = subprocess.run([sys.executable, "-B", __file__, directory, str(binaries)])
            self.assertEqual(worker.returncode, 75)
            ledger = fixture.ledger("next")
            challenge = staged["challenge"]
            expected = staged["recordSHA256"]
            with self.assertRaisesRegex(ValueError, "no pending"):
                ledger.recover_pending(fixture.store(), authorize_transition=fixture.auth)
            with self.assertRaisesRegex(ValueError, "delivery identity mismatch"):
                ledger.recover_delivery(challenge, digest(b"wrong record"), fixture.store())
            result, receipt, signature = ledger.recover_delivery(challenge, expected, fixture.store())
            self.assertEqual(digest(result), expected)
            self.assertEqual(json.loads(receipt), staged)
            self.assertEqual(ledger.recover_delivery(challenge, expected, fixture.store()),
                             (result, receipt, signature))
            with fixture.store().connect() as connection:
                self.assertEqual(connection.execute("SELECT generation FROM state").fetchone(), (1,))
            fixture.store().retire(staged["afterSHA256"])
            with self.assertRaisesRegex(ValueError, "retired"):
                ledger.recover_delivery(challenge, expected, fixture.store())


    def test_open_connection_cannot_deliver_under_retired_root(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            fixture, _, _ = self.setup_fixture(directory)
            old_ledger = fixture.ledger("root")
            opened_before_rotation = old_ledger._connect()
            try:
                transition = json.loads(fixture.stage(old_ledger))
                with patch.object(old_ledger, "_connect", return_value=opened_before_rotation):
                    with self.assertRaisesRegex(ValueError, "authority root changed"):
                        old_ledger.recover_pending(fixture.store(), authorize_transition=fixture.auth)
                opened_before_rotation = sqlite3.connect(fixture.local, isolation_level=None)
                fixture.ledger("next").recover_pending(fixture.store(),
                                                       authorize_transition=fixture.auth)
                with patch.object(old_ledger, "_connect", return_value=opened_before_rotation):
                    with self.assertRaisesRegex(ValueError, "authority root changed"):
                        old_ledger.recover_delivery(transition["challenge"], transition["recordSHA256"],
                                                    fixture.store())
            finally:
                opened_before_rotation.close()


if __name__ == "__main__":
    fixture = Fixture(Path(sys.argv[1]), Path(sys.argv[2]))
    fixture.ledger("next").recover_pending(fixture.store(), authorize_transition=fixture.auth)
    os._exit(75)
