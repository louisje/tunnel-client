"""Real Ed25519 and process-death tests for witness generation commits."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from authority_checkpoint_store import CheckpointStore
from authority_witness_journal import WitnessJournal, public_key, rotation_validator
from authority_witness_rotation import genesis, prepare, proposal, validate_record
from rollback_authority import ZERO, sha, sign


class WitnessJournalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        def key(name):
            p = root / name
            subprocess.run(['/usr/bin/openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(p)],
                           check=True, capture_output=True)
            p.chmod(0o600)
            return p
        self.old, self.new, self.recovery = key('old'), key('new'), key('recovery')
        self.registry = sha(b'isolated journal')
        self.db = root / 'witness.sqlite'
        CheckpointStore.provision(self.db, self.registry, ZERO)
        self.initial = genesis(self.registry, public_key(self.old))
        self.genesis = sha(self.initial)
        msg = proposal(self.registry, 0, self.genesis, public_key(self.old), public_key(self.new), 0, ZERO)
        self.updated = prepare(self.initial, self.genesis, self.genesis, self.registry,
                               public_key(self.recovery), set(), self.db, public_key(self.new),
                               sign(self.old, msg), sign(self.new, msg), sign(self.recovery, msg))
        self.root = root / 'journal'
        self.root.mkdir(mode=0o700)
        self.journal = WitnessJournal(self.root)
        self.journal.initialize(self.initial, self.old.read_bytes())
        self.validate = rotation_validator(self.registry, self.genesis, public_key(self.recovery), set(), self.db)

    def test_process_crash_at_each_commit_boundary(self):
        for point in ('staged', 'prepared', 'committed', 'retired'):
            with self.subTest(point=point):
                root = Path(self.tmp.name) / ('case-' + point)
                root.mkdir(mode=0o700)
                j = WitnessJournal(root)
                j.initialize(self.initial, self.old.read_bytes())
                pid = os.fork()
                if pid == 0:
                    try:
                        def fault(at):
                            if at == point:
                                os._exit(73)
                        j.rotate(self.genesis, self.updated, self.new.read_bytes(), self.validate, fault)
                    finally:
                        os._exit(74)
                _, status = os.waitpid(pid, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), 73)
                with j.lease():
                    selected = j.recover_locked(self.validate)
                self.assertEqual(selected, self.genesis if point == 'staged' else sha(self.updated))
                if point != 'staged':
                    self.assertFalse((root / ('generation-' + self.genesis) / 'private.pem').exists())
                    with self.assertRaises(ValueError):
                        j.rotate(self.genesis, self.updated, self.new.read_bytes(), self.validate)

    def test_forged_transition_never_commits(self):
        with self.assertRaises(ValueError):
            self.journal.rotate(self.genesis, self.updated, self.old.read_bytes(), self.validate)
        self.assertEqual(self.journal.active(), self.genesis)
        self.assertFalse((self.root / 'pending').exists())

    def test_concurrent_writers_one_wins(self):
        read, write = os.pipe()
        children = []
        for _ in range(2):
            pid = os.fork()
            if pid == 0:
                os.close(write)
                os.read(read, 1)
                try:
                    self.journal.rotate(self.genesis, self.updated, self.new.read_bytes(), self.validate)
                except ValueError:
                    os._exit(1)
                except Exception:
                    os._exit(2)
                os._exit(0)
            children.append(pid)
        os.close(read)
        os.write(write, b'xx')
        os.close(write)
        results = sorted(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in children)
        self.assertEqual(results, [0, 1])
        self.assertEqual(self.journal.active(), sha(self.updated))


if __name__ == '__main__':
    unittest.main()
