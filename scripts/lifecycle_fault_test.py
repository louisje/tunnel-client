import unittest,tempfile,hashlib
from pathlib import Path
from unittest.mock import patch
from storage_lifecycle import Owner,Manager,mount_owner
from fuse_supervisor import CleanupPending
from toolchain_storage import SealedStore,Budget
from contextlib import contextmanager
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);(self.root/"x").write_bytes(b"x");self.b=Budget(8192)
 def store(self):
  return SealedStore({"go":{"x":{"sha256":hashlib.sha256(b"x").hexdigest(),"size":1,"executable":False}}},{"go":self.root},{"go":1},self.b,{"go":b"x"})
 def test_direct_close(self):
  s=self.store();o=Owner(s,1)
  with self.assertRaises(ValueError):s.close()
  o.close();self.assertEqual(self.b.used,0)
 def test_aba(self):
  m=Manager();a=m.replace(self.store());l=m.borrow(a.generation);b=m.replace(self.store())
  with self.assertRaises(ValueError):m.borrow(a.generation)
  self.assertEqual(a.state,"CLOSING");l.close();b.close();self.assertEqual(self.b.used,0)
 def test_join_pending(self):
  o=Owner(self.store(),1);p=CleanupPending(123,b"/fake",True)
  @contextmanager
  def fake(*args):
   yield 123
   raise p
  with patch("storage_lifecycle.mounted",fake):
   with self.assertRaises(CleanupPending):
    with mount_owner(o,1,self.root):pass
  self.assertEqual(o.state,"QUARANTINED");self.assertGreater(self.b.used,0)
  with patch("fuse_supervisor.os.waitpid",side_effect=[(0,0),(123,0)]):
   o.reap();self.assertGreater(self.b.used,0);o.reap()
  self.assertEqual(o.state,"CLOSED");self.assertEqual(self.b.used,0)
 def test_unmount_pending(self):
  p=CleanupPending(None,b"/fake",False,(1,"2"))
  with patch("fuse_supervisor.mount_identity",return_value=(1,"2")), patch("fuse_supervisor.ctypes.CDLL") as lib:
   lib.return_value.umount2.side_effect=[-1,0]
   self.assertFalse(p.reap());self.assertTrue(p.reap())
 def test_active_reap(self):
  m=Manager();o=m.replace(self.store());m.reap();self.assertEqual(o.state,"ACTIVE");o.close()
 def test_mount_aba(self):
  p=CleanupPending(None,b"/fake",False,(1,"2"))
  with patch("fuse_supervisor.mount_identity",return_value=(1,"3")),patch("fuse_supervisor.ctypes.CDLL") as lib:
   self.assertFalse(p.reap());lib.assert_not_called()
 def test_concurrent_reap(self):
  import concurrent.futures
  m=Manager();o=m.replace(self.store());l=o.borrow(o.generation);p=CleanupPending(123,b"/fake",True);o.quarantine(l,p)
  n=m.replace(self.store())
  with patch("fuse_supervisor.os.waitpid",return_value=(123,0)) as w:
   with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda _:m.reap(),range(8)))
   self.assertEqual(w.call_count,1)
  self.assertEqual(o.state,"CLOSED");self.assertEqual(n.state,"ACTIVE");n.close();self.assertEqual(self.b.used,0)
if __name__=="__main__":unittest.main()
