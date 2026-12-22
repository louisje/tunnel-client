import unittest,tempfile,os,struct,errno
from pathlib import Path
from sealed_fuse import Snapshot
from source_provenance import canonical
import hashlib
def manifest(p):
 return canonical({x.relative_to(p).as_posix():{"sha256":hashlib.sha256(x.read_bytes()).hexdigest(),"executable":bool(x.stat().st_mode&0o100)} for x in p.rglob("*") if x.is_file() and not x.is_symlink()})
class SnapshotTest(unittest.TestCase):
 def test_tree(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/"sub").mkdir();(p/"sub/a").write_bytes(b"abc");(p/"sub/a").chmod(0o755)
   s=Snapshot(p,manifest(p))
   try:
    i=s.ids["sub/a"];(p/"sub/a").write_bytes(b"changed")
    self.assertEqual(s.reply(15,i,struct.pack("<QQI",i,0,10)),b"abc")
    self.assertEqual(s.reply(15,i,struct.pack("<QQI",i,3,10)),b"")
    self.assertEqual(s.nodes[i-1][4],0o100555)
    for op,node,data in [(1,1,b"../a\0"),(1,1,b"missing\0"),(14,i,struct.pack("<I",1)),(15,i,struct.pack("<QQI",99,0,1)),(16,i,b"")]:
     with self.assertRaises(OSError):s.reply(op,node,data)
   finally:s.close()
 def test_limits_links(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/"a").write_bytes(b"abc")
   for kwargs in ({"max_bytes":2},{"max_entries":1}):
    with self.assertRaises(ValueError):Snapshot(p,manifest(p),**kwargs)
   (p/"b").symlink_to(p/"a")
   with self.assertRaises(ValueError):Snapshot(p,manifest(p))
   (p/"b").unlink();(p/"b").hardlink_to(p/"a")
   with self.assertRaises(ValueError):Snapshot(p,manifest(p))
 def test_manifest(self):
  import hashlib
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/"a").write_bytes(b"abc")
   expected={"a":{"sha256":hashlib.sha256(b"abc").hexdigest(),"executable":False}}
   s=Snapshot(p,canonical(expected));s.close()
   (p/"a").chmod(0o755)
   with self.assertRaises(ValueError):Snapshot(p,canonical(expected))
   (p/"a").chmod(0o644);(p/"a").write_bytes(b"bad")
   with self.assertRaises(ValueError):Snapshot(p,canonical(expected))
 def test_protocol(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/"a").write_bytes(b"abc");s=Snapshot(p,manifest(p))
   try:
    for raw in (b"x",struct.pack("<IIQQIIII",41,3,1,1,0,0,0,0)):
     r,w=os.pipe()
     try:
      os.write(w,raw);os.close(w);w=-1
      with self.assertRaises(ValueError):s.serve(r)
     finally:
      os.close(r)
      if w!=-1:os.close(w)
   finally:s.close()
 def test_bounds_and_pagination(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)
   for name in ("a","b","c"):(p/name).write_bytes(b"x")
   s=Snapshot(p,manifest(p))
   try:
    for op,node,data,code in [(999,1,b"",errno.ENOSYS),(1,1,b"a\0b\0",errno.EINVAL),(15,2,struct.pack("<QQI",2,0,131073),errno.EINVAL),(15,2,struct.pack("<QQI",3,0,1),errno.EINVAL)]:
     with self.assertRaises(OSError) as e:s.reply(op,node,data)
     self.assertEqual(e.exception.errno,code)
    pos=0;names=[]
    while True:
     raw=s.reply(28,1,struct.pack("<QQI",1,pos,32))
     if not raw:break
     _,pos,n,_=struct.unpack_from("<QQII",raw)
     names.append(raw[24:24+n].decode())
    self.assertEqual(names,[".","..","a","b","c"])
    self.assertEqual(s.reply(28,1,struct.pack("<QQI",1,0,1)),b"")
   finally:s.close()
   with self.assertRaises(ValueError):Snapshot(p,manifest(p),max_bytes=3)
if __name__=="__main__":unittest.main()
