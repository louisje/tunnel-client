import unittest,tempfile,hashlib,concurrent.futures,os,fcntl
from pathlib import Path
from toolchain_storage import SealedStore,Budget,CloseNotAttempted
class Tests(unittest.TestCase):
 def test_storage(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);a=root/"a";b=root/"b";a.mkdir();b.mkdir();(a/"empty").mkdir()
   for p in (a/"x",b/"y"):p.write_bytes(b"abc")
   (b/"y").chmod(0o755)
   h=hashlib.sha256(b"abc").hexdigest();groups={"go":{"x":{"sha256":h,"size":3,"executable":False}},"ui":{"y":{"sha256":h,"size":3,"executable":True}}}
   budget=Budget(8192)
   def make():return SealedStore(groups,{"go":a,"ui":b},{"go":3,"ui":3},budget,{"go":b"a","ui":b"b"})
   s=make()
   try:
    import json
    m=json.loads(s.metadata);self.assertEqual(m["uniqueBytes"],3);self.assertEqual(m["directories"]["go"],["empty"]);self.assertEqual(budget.used,s.size)
    (a/"x").write_bytes(b"bad");self.assertEqual(s.read("go","x"),b"abc")
    with self.assertRaises(ValueError):make()
    self.assertEqual(budget.used,s.size)
    with self.assertRaises(OSError):os.pwrite(s._fd,b"x",0)
   finally:s.close();s.close()
   self.assertEqual(budget.used,0)
   (a/"x").write_bytes(b"abc")
   with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    def cycle(i):
     try:t=make()
     except ValueError:return
     t.close()
    list(pool.map(cycle,range(12)))
   self.assertEqual(budget.used,0)
   with self.assertRaises(ValueError):SealedStore(groups,{"go":a,"ui":b},{"go":3,"ui":3},Budget(4),{"go":b"a","ui":b"b"})
 def test_accounting_faults(self):
  from unittest.mock import patch
  from toolchain_storage import Lease
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/"x").write_bytes(b"abc")
   groups={"go":{"x":{"sha256":hashlib.sha256(b"abc").hexdigest(),"size":3,"executable":False}}}
   budget=Budget(8192)
   def make():return SealedStore(groups,{"go":root},{"go":3},budget,{"go":b"a"})
   for obj,name in ((os,"memfd_create"),(os,"pwrite"),(fcntl,"fcntl"),(Lease,"transfer")):
    with self.subTest(name=name),patch.object(obj,name,side_effect=OSError("injected")):
     with self.assertRaises(OSError):make()
     self.assertEqual(budget.snapshot()["used"],0)
     self.assertEqual(budget.snapshot()["entries"],[])
   store=make()
   with patch.object(os,"close",side_effect=CloseNotAttempted("injected before close")):
    with self.assertRaises(OSError):store.close()
   self.assertEqual(budget.snapshot()["used"],store.size)
   store.close();self.assertEqual(budget.snapshot()["used"],0)
 def test_combined_rollback_and_close(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/"x").write_bytes(b"abc")
   groups={"go":{"x":{"sha256":hashlib.sha256(b"abc").hexdigest(),"size":3,"executable":False}}}
   budget=Budget(8192);real_close=os.close;fds=[];real_create=os.memfd_create
   def create(*a,**k):
    fd=real_create(*a,**k);fds.append(fd);return fd
   def close(fd):
    if fd in fds:raise CloseNotAttempted("pre-syscall injection")
    return real_close(fd)
   with patch.object(os,"memfd_create",side_effect=create),patch.object(os,"pwrite",side_effect=OSError("write fault")),patch.object(os,"close",side_effect=close):
    with self.assertRaisesRegex(OSError,"write fault"):SealedStore(groups,{"go":root},{"go":3},budget,{"go":b"a"})
    self.assertEqual(budget.snapshot()["pendingCleanup"],1)
    self.assertGreater(budget.snapshot()["states"]["QUARANTINED"],0)
    budget.reap_cleanup()
    self.assertEqual(budget.snapshot()["pendingCleanup"],1)
   from storage_lifecycle import Manager
   manager=Manager(budget);manager.reap();manager.reap()
   self.assertEqual(budget.snapshot()["used"],0)
   self.assertEqual(budget.snapshot()["pendingCleanup"],0)
 def test_close_consumed_fd(self):
  import errno
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/"x").write_bytes(b"abc")
   groups={"go":{"x":{"sha256":hashlib.sha256(b"abc").hexdigest(),"size":3,"executable":False}}}
   budget=Budget(8192);store=SealedStore(groups,{"go":root},{"go":3},budget,{"go":b"a"})
   fd=store._fd;real_close=os.close;replacement=[]
   def close(n):
    real_close(n);replacement.append(os.open("/dev/null",os.O_RDONLY))
    raise OSError(errno.EINTR,"consumed")
   try:
    with patch.object(os,"close",side_effect=close):
     with self.assertRaises(OSError):store.close()
    store.close()
    self.assertEqual(budget.snapshot()["used"],0)
    os.fstat(replacement[0])
   finally:
    for n in replacement:real_close(n)
 def test_owner_close_errors_across_generation(self):
  import errno
  from unittest.mock import patch
  from storage_lifecycle import Manager
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/"x").write_bytes(b"abc")
   groups={"go":{"x":{"sha256":hashlib.sha256(b"abc").hexdigest(),"size":3,"executable":False}}}
   budget=Budget(8192);manager=Manager(budget)
   def make():return SealedStore(groups,{"go":root},{"go":3},budget,{"go":b"a"})
   first=make();old=manager.replace(first);second=make()
   with patch.object(os,"close",side_effect=CloseNotAttempted("before syscall")):
    new=manager.replace(second)
    self.assertEqual(old.state,"QUARANTINED")
    self.assertEqual(budget.snapshot()["used"],first.size+second.size)
   manager.reap();manager.reap()
   self.assertEqual(old.state,"CLOSED")
   self.assertEqual(budget.snapshot()["used"],second.size)
   os.close(second._fd)
   with self.assertRaises(OSError) as error:new.close()
   self.assertEqual(error.exception.errno,errno.EBADF)
   self.assertEqual(new.state,"CLOSED")
   new.close();manager.reap()
   self.assertEqual(budget.snapshot()["used"],0)
if __name__=="__main__":unittest.main()
