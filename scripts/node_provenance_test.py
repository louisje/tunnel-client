import unittest,tempfile,struct
from node_executor import config_policy,command
from pathlib import Path
from node_provenance import loader_map,file_record,elf_bytes,enforce_pin,symlink_chain
from source_provenance import canonical,verify_manifest
class Tests(unittest.TestCase):
 def test_loader(self):
  self.assertEqual(loader_map("libc.so.6 => /lib/libc.so.6 (0x123)"),{"libc.so.6":"/lib/libc.so.6"})
  for raw in ("libx => not found","libx => relative (0x123)","libx => /a (0x1)\nlibx => /b (0x2)"):
   with self.assertRaises(ValueError):loader_map(raw)
 def test_replacement(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/"a").write_bytes(b"a");(p/"b").write_bytes(b"b");link=p/"link";link.symlink_to("a")
   raw=canonical(file_record(link));link.unlink();link.symlink_to("b")
   with self.assertRaises(ValueError):verify_manifest(raw,file_record(link))
 def test_missing(self):
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises(FileNotFoundError):file_record(Path(d)/"missing")
   with self.assertRaises(ValueError):file_record(Path(d))
 def test_pin(self):
  with self.assertRaises(ValueError):enforce_pin({"pinMatches":False})
  enforce_pin({"pinMatches":False},diagnostic=True)
 def test_chain(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/"a").write_bytes(b"a");(p/"b").symlink_to("a");(p/"c").symlink_to("b")
   self.assertEqual(len(symlink_chain(p/"c")),2)
   raw=canonical(file_record(p/"c"));(p/"c").unlink();(p/"c").symlink_to("a")
   with self.assertRaises(ValueError):verify_manifest(raw,file_record(p/"c"))
 def test_elf_invalid(self):
  for raw in (b"",b"\x7fELF"+bytes(60),b"\x7fELF\x02\x01\x01"+bytes(57)):
   with self.assertRaises(ValueError):elf_bytes(raw)
 def test_dynamic_bounds(self):
  raw=bytearray(320);raw[:7]=b"\x7fELF\x02\x01\x01"
  struct.pack_into("<HHIQQQIHHHHHH",raw,16,3,183,1,0,64,0,0,64,56,2,0,0,0)
  struct.pack_into("<IIQQQQQQ",raw,64,1,5,0,0,0,320,320,1)
  struct.pack_into("<IIQQQQQQ",raw,120,2,4,176,176,0,64,64,8)
  for i,(k,v) in enumerate(((5,256),(10,16),(1,0),(0,0))):struct.pack_into("<qQ",raw,176+i*16,k,v)
  raw[256:263]=b"lib.so\0"
  self.assertEqual(elf_bytes(raw)["needed"],["lib.so"])
  for off,value in ((152,255),(184,999),(200,999),(216,99),(224,1)):
   bad=bytearray(raw);struct.pack_into("<Q",bad,off,value)
   with self.assertRaises(ValueError):elf_bytes(bad)
 def test_config_policy(self):
  config_policy(b"# comment")
  for raw in (b".include /etc/foo",b"x=$ENV::HOME",b"module = /tmp/provider.so"):
   with self.assertRaises(ValueError):config_policy(raw)
  with self.assertRaises(ValueError):command({"pinMatches":False},"/missing",[])
if __name__=="__main__":unittest.main()
