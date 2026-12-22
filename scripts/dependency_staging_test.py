import unittest,tempfile,hashlib
from pathlib import Path
from dependency_staging import stage,verify,NAMES
class StagingTest(unittest.TestCase):
    def test_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"src";src.mkdir()
            pins={}
            for name in NAMES:
                (src/name).write_bytes(name.encode());pins[name]=hashlib.sha256(name.encode()).hexdigest()
            stage(src,root/"work",pins)
            for name in NAMES:
                p=root/"work"/name;p.write_bytes(b"tampered")
                with self.assertRaises(ValueError):verify(root/"work",pins)
                p.write_bytes(name.encode())
            with self.assertRaises(FileExistsError):stage(src,root/"work",pins)
            (src/"go.mod").unlink();(src/"go.mod").symlink_to(src/"go.sum")
            with self.assertRaises(ValueError):verify(src,pins)
