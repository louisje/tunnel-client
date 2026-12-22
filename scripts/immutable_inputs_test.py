import tempfile
import unittest
from pathlib import Path
from immutable_inputs import *
class InputsTest(unittest.TestCase):
    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/"a";p.write_bytes(b"a")
            raw=canonical(inventory(root));verify_prepost(raw,root)
            p.write_bytes(b"b")
            with self.assertRaises(ValueError):verify_prepost(raw,root)
            p.write_bytes(b"a");p.chmod(0o755)
            with self.assertRaises(ValueError):verify_prepost(raw,root)
    def test_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/"a";p.touch();q=root/"b";q.hardlink_to(p)
            with self.assertRaises(ValueError):inventory(root)
            q.unlink();q.symlink_to(p)
            with self.assertRaises(ValueError):inventory(root)
    def test_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/"src";root.mkdir();(root/"a").write_bytes(b"a")
            source={"files":[{"path":"a","sha256":digest(b"a"),"executable":False}]}
            dest=base/"stage";stage_source(root,dest,source)
            (root/"a").write_bytes(b"b");self.assertEqual((dest/"a").read_bytes(),b"a")
            with self.assertRaises(ValueError):stage_source(root,base/"other",source)
    def test_environment(self):
        env=ui_environment("/usr/bin/node","/tmp/home","/tmp/temp","/tmp/assets","/tmp/corepack")
        self.assertNotIn("NODE_OPTIONS",env);self.assertNotIn("HTTP_PROXY",env)
        self.assertEqual(env["COREPACK_ENABLE_NETWORK"],"0")
        with self.assertRaises(ValueError):ui_environment("node","/tmp/home","/tmp/temp","/tmp/assets","/tmp/corepack")
if __name__=="__main__":unittest.main()
