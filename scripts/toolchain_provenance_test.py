import tempfile,unittest
from pathlib import Path
from immutable_inputs import inventory
from source_provenance import canonical,verify_manifest
from toolchain_provenance import capture,elf_static
import struct
class Tests(unittest.TestCase):
 def test_missing(self):
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises(ValueError):capture(Path(d))
 def test_mutation(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);f=p/"a";f.write_bytes(b"a");raw=canonical(inventory(p))
   for change in (lambda:f.chmod(0o755),lambda:f.write_bytes(b"b")):
    change()
    with self.assertRaises(ValueError):verify_manifest(raw,inventory(p))
 def test_links(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/"a").write_bytes(b"a");(p/"b").symlink_to("a")
   with self.assertRaises(ValueError):inventory(p)
   (p/"b").unlink();(p/"b").hardlink_to(p/"a")
   with self.assertRaises(ValueError):inventory(p)
 def test_elf(self):
  raw=bytearray(128)
  raw[:7]=b"\x7fELF\x02\x01\x01"
  struct.pack_into("<HHIQQQIHHHHHH",raw,16,2,183,1,0x1000,64,0,0,64,56,1,0,0,0)
  struct.pack_into("<IIQQQQQQ",raw,64,1,5,120,0x1000,0,8,8,1)
  self.assertEqual(elf_static(raw)["needed"],[])
  for offset,value in ((18,62),(4,1),(5,2),(64,2),(64,3),(68,4),(96,255)):
   bad=bytearray(raw);bad[offset]=value
   with self.assertRaises(ValueError):elf_static(bad)
  with self.assertRaises(ValueError):elf_static(raw[:100])
 def test_manifest_shape(self):
  for raw in (b'{"a":1,"a":1}',b'{"a":1}',canonical({"a":2})):
   with self.assertRaises(ValueError):verify_manifest(raw,{"a":1})
if __name__=="__main__":unittest.main()
