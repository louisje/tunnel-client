import unittest,tempfile,hashlib,os
from pathlib import Path
from toolchain_storage import SealedStore,Budget,bind_origins,open_beneath,StoreFuse
from source_provenance import canonical
class Tests(unittest.TestCase):
 def test_transfer(self):
  b=Budget(10);a=b.reserve(10);c=a.transfer();a.close();self.assertEqual(b.used,10)
  with self.assertRaises(ValueError):a.transfer()
  c.close();self.assertEqual(b.used,0)
 def test_projection(self):
  with self.assertRaises(ValueError):bind_origins({"ui":{"x":{"sha256":"a"*64,"size":1,"executable":False}}},{"ui":canonical({})})
 def test_symlink(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/"real").mkdir();(p/"real/x").write_bytes(b"x");(p/"link").symlink_to("real")
   with self.assertRaises(OSError):open_beneath(p,"link/x")
 def test_topology(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/"extra").mkdir();b=Budget(8192)
   with self.assertRaises(ValueError):SealedStore({"go":{}},{"go":p},{"go":1},b,{"go":b"x"},{"go":[]})
   self.assertEqual(b.used,0)
 def test_bounds_and_mode(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/"x").write_bytes(b"abc");(p/"y").write_bytes(b"abc");(p/"y").chmod(0o755)
   h=hashlib.sha256(b"abc").hexdigest();b=Budget(8192)
   s=SealedStore({"go":{k:{"sha256":h,"size":3,"executable":k=="y"} for k in ("x","y")}},{"go":p},{"go":6},b,{"go":b"x"})
   try:
    self.assertEqual(s.read("go","x",1,1),b"b")
    with self.assertRaises(ValueError):s.read("go","x",0,131073)
    f=StoreFuse(s);x=f.nodes[f.ids["go/x"]-1];y=f.nodes[f.ids["go/y"]-1]
    self.assertEqual(x[2],y[2]);self.assertNotEqual(x[4],y[4])
    with self.assertRaises(TypeError):f.ids["bad"]=1
    with self.assertRaises(AttributeError):s.metadata=b"bad"
   finally:s.close()
   self.assertEqual(b.used,0)
if __name__=="__main__":unittest.main()
