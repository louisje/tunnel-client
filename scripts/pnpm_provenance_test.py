import unittest,tempfile,json
from pathlib import Path
from pnpm_provenance import capture
from immutable_inputs import inventory
from source_provenance import canonical,verify_manifest
class Tests(unittest.TestCase):
 def test_pin(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)
   for pin in ("pnpm@12.14.0","pnpm@12.14.0+sha512.bad","npm@12.14.0+sha512."+"a"*128):
    with self.assertRaises(ValueError):capture(p,p,pin)
 def test_receipt(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/".corepack").write_text(json.dumps({"locator":{},"hash":"bad"}))
   with self.assertRaises(ValueError):capture(p,p,"pnpm@12.14.0+sha512."+"a"*128)
 def test_tree(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);f=p/"native";f.write_bytes(b"a");raw=canonical(inventory(p));f.write_bytes(b"b")
   with self.assertRaises(ValueError):verify_manifest(raw,inventory(p))
   (p/"link").symlink_to(f)
   with self.assertRaises(ValueError):inventory(p)
if __name__=="__main__":unittest.main()
