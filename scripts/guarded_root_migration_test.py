"""Guarded root migration with real signatures, SQLite and fresh processes."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from archive_provenance import digest
from authority_checkpoint_store import CheckpointStore
from authority_key_generation import KeyGeneration, rotation_bytes
from authority_lifecycle import CheckpointLedger, guarded_rotation_bytes, snapshot
from external_authority_fixture import RID
from source_provenance import canonical


class Fixture:
    def __init__(self, directory, binaries):
        self.local = directory / "registry"
        self.external = directory / "checkpoint"
        self.signer = binaries / "signer"
        self.helper = binaries / "helper"
        self.pin = (binaries / "helper-pin").read_text().strip()
        self.keys = {role: subprocess.check_output([self.signer, role, "public"])
                     for role in ("root", "next", "collector")}

    def sign(self, role, raw, domain):
        with tempfile.NamedTemporaryFile() as payload:
            payload.write(raw)
            payload.flush()
            return subprocess.check_output([self.signer, role, payload.name, domain])

    def ledger(self, role):
        return CheckpointLedger(self.local, RID, self.keys[role], self.helper,
                                self.pin, receipt_key=self.keys["collector"])

    def store(self):
        return CheckpointStore(self.external, RID,
                               lambda raw: self.sign("collector", raw, "receipt"),
                               lambda _: True, helper_path=self.helper, helper_pin=self.pin)

    def auth(self, raw, generation=0):
        role = ("root", "next")[generation]
        return generation, self.sign(role, canonical(dict(schemaVersion=1, generation=generation,
                                                  receipt=json.loads(raw))), "transition")

    def stage(self, ledger):
        raw = guarded_rotation_bytes(RID, 0, self.keys["root"], self.keys["next"])
        return ledger.stage_root_rotation(self.store(), 0, self.keys["next"],
                                          self.sign("root", raw, "rotation"),
                                          self.sign("next", raw, "rotation"))


def worker(fixture, mode):
    if mode in ("recover", "recover-next"):
        ledger = fixture.ledger("next")
        ledger.recover_pending(fixture.store(), authorize_transition=lambda raw: fixture.auth(raw, int(mode == "recover-next")))
        fixture.store().require(RID, digest(snapshot(ledger)))
        return 0
    if mode == "before":
        fixture.stage(fixture.ledger("root"))
        os._exit(71)
    if mode == "after":
        raw = fixture.stage(fixture.ledger("root"))
        generation, signature = fixture.auth(raw)
        fixture.store().advance(raw, generation=generation, signature=signature)
        os._exit(72)

    ledger = fixture.ledger("root")
    connect = ledger._connect

    class BarrierConnection:
        def __init__(self):
            self.db = connect()

        def execute(self, sql, *args):
            if sql == "BEGIN IMMEDIATE":
                print("CAS READY", flush=True)
                if sys.stdin.readline() != "go\n":
                    raise RuntimeError("barrier cancelled")
            return self.db.execute(sql, *args)

        def close(self):
            self.db.close()

    ledger._connect = BarrierConnection
    try:
        fixture.stage(ledger)
    except ValueError as exc:
        if str(exc) != "authority root changed":
            raise
        return 2
    return 0


class GuardedMigrationTest(unittest.TestCase):
    def test_restart_at_both_commits_and_cas_race(self):
        binaries = Path(Path("/tmp/tunnel-l65c-final.latest").read_text().strip())
        for mode in ("positive", "before", "after", "race"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                import external_artifact_authority as ea

                directory = Path(directory)
                f = Fixture(directory, binaries)
                ea.provision(f.local, RID, f.keys["root"], f.pin)
                initial = digest(snapshot(f.ledger("root")))
                CheckpointStore.provision(f.external, RID, initial)
                KeyGeneration(f.store(), f.helper, f.pin).initialize(f.keys["root"])
                command = [sys.executable, "-B", __file__, str(directory), str(binaries)]
                if mode == "positive":
                    f.stage(f.ledger("root"))
                elif mode == "race":
                    from contextlib import ExitStack
                    with ExitStack() as stack:
                        processes = []
                        for _ in range(2):
                            process = subprocess.Popen(command + [mode], stdin=subprocess.PIPE,
                                                       stdout=subprocess.PIPE, text=True)
                            processes.append(process)
                            stack.callback(lambda p=process: p.kill() if p.poll() is None else None)
                        for process in processes:
                            self.assertEqual(process.stdout.readline(), "CAS READY\n")
                        for process in processes:
                            process.stdin.write("go\n")
                            process.stdin.flush()
                        for process in processes:
                            process.communicate()
                        self.assertEqual(sorted(p.returncode for p in processes), [0, 2])
                else:
                    self.assertEqual(subprocess.run(command + [mode]).returncode,
                                     {"before": 71, "after": 72}[mode])
                with self.assertRaisesRegex(ValueError, "identity mismatch"):
                    f.ledger("root")
                current = digest(snapshot(f.ledger("next")))
                self.assertNotEqual(current, initial)
                f.store().require(RID, current if mode == "after" else initial)
                if mode == "after":
                    rotation = rotation_bytes(RID, 0, f.keys["root"], f.keys["next"])
                    KeyGeneration(f.store(), f.helper, f.pin).rotate(
                        0, f.keys["root"], f.keys["next"], f.sign("root", rotation, "rotation"),
                        f.sign("next", rotation, "rotation"),
                    )
                    with self.assertRaisesRegex(ValueError, "generation mismatch"):
                        f.ledger("next").recover_pending(f.store(), authorize_transition=f.auth)
                subprocess.run(command + ["recover-next" if mode == "after" else "recover"], check=True)
                f.store().require(RID, current)
                with self.assertRaisesRegex(ValueError, "no pending"):
                    f.ledger("next").recover_pending(f.store(), authorize_transition=f.auth)
                with sqlite3.connect(f.external) as db:
                    self.assertEqual(db.execute("SELECT generation FROM state").fetchone(), (1,))
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM receipts").fetchone(), (1,))


if __name__ == "__main__":
    sys.exit(worker(Fixture(Path(sys.argv[1]), Path(sys.argv[2])), sys.argv[3]))
