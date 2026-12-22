import tempfile
import unittest
from pathlib import Path
from isolated_build import command
from immutable_inputs import inventory,verify_prepost
from source_provenance import canonical
class SandboxTest(unittest.TestCase):
    def test_mount_policy(self):
        with tempfile.TemporaryDirectory() as t:
            roots=[Path(t)/x for x in ("src","go","modules","work")]
            for p in roots:p.mkdir()
            a=command(*roots)
            self.assertIn("--clearenv",a);self.assertIn("--unshare-net",a)
            self.assertEqual(a[a.index("--cap-drop")+1],"ALL")
            self.assertEqual(a.count("--ro-bind"),3);self.assertEqual(a.count("--bind"),1)
            with self.assertRaises(ValueError):command(*roots[:3],roots[0])
            with self.assertRaises(ValueError):command(*roots,flavor="unknown")
    def test_external_writer_detected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=root/"a";p.write_text("original")
            raw=canonical(inventory(root));p.write_text("changed")
            with self.assertRaises(ValueError):verify_prepost(raw,root)
if __name__=="__main__":unittest.main()
