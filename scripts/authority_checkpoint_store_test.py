import tempfile
import unittest
from pathlib import Path
from authority_checkpoint_store import CheckpointStore
from source_provenance import canonical
from archive_provenance import digest

class StoreTest(unittest.TestCase):
    def test_transition_restart_retirement(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"external.sqlite"
            rid,before,after,challenge,record=[digest(bytes([n])) for n in range(1,6)]
            CheckpointStore.provision(p,rid,before)
            raw=canonical(dict(schemaVersion=1,registryID=rid,challenge=challenge,recordSHA256=record,beforeSHA256=before,afterSHA256=after))
            s=CheckpointStore(p,rid,lambda _:bytes(64),lambda _:False)
            with self.assertRaisesRegex(ValueError,"unauthorized"):s.advance(raw)
            s.require(rid,before)
            s=CheckpointStore(p,rid,lambda _:bytes(64),lambda x:x==raw)
            self.assertEqual(s.advance(raw),bytes(64))
            s=CheckpointStore(p,rid,lambda _:bytes(64),lambda x:x==raw)
            s.require(rid,after)
            with self.assertRaisesRegex(ValueError,"mismatch"):s.require(rid,before)
            with self.assertRaisesRegex(ValueError,"CAS"):s.advance(raw)
            s.retire(after)
            with self.assertRaisesRegex(ValueError,"retired"):s.require(rid,after)
            with self.assertRaisesRegex(ValueError,"retirement"):s.retire(after)
            with self.assertRaises(FileExistsError):CheckpointStore.provision(p,rid,before)
