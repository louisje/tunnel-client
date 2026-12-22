import unittest,tempfile,hashlib
from pathlib import Path
from source_provenance import canonical
from unified_executor import ExecutorManager,run
from executor_authority import historical_policy
class Tests(unittest.TestCase):
 def test_authority(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/"policy";v=dict(schemaVersion=1,**historical_policy())
   raw=canonical(v);p.write_bytes(raw);p.chmod(0o444);digest=hashlib.sha256(raw).hexdigest()
   m=ExecutorManager.from_authority(d,p,digest);self.assertEqual(m._digest,v["expected_digest"])
   with self.assertRaises(ValueError):ExecutorManager.from_authority(d,p,"b"*64)
   with self.assertRaises(ValueError):ExecutorManager(d,**historical_policy())
   with self.assertRaises(ValueError):run(_admitted=True)
   p.chmod(0o644)
   bad=canonical(dict(v,expected_digest="a"*64));p.write_bytes(bad);p.chmod(0o444)
   with self.assertRaisesRegex(ValueError,"untrusted"):ExecutorManager.from_authority(d,p,hashlib.sha256(bad).hexdigest())
   p.chmod(0o644);p.write_bytes(raw)
   with self.assertRaises(ValueError):ExecutorManager.from_authority(d,p,digest)
 def test_budget_ownership(self):
  import os
  from unittest.mock import patch
  from toolchain_storage import Budget,SealedStore,CloseNotAttempted
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/"policy";raw=canonical(dict(schemaVersion=1,**historical_policy()));p.write_bytes(raw);p.chmod(0o444)
   m=ExecutorManager.from_authority(d,p,hashlib.sha256(raw).hexdigest())
   self.assertEqual(m._budget.limit,480*1024**2)
   source=root/"source";source.mkdir();(source/"x").write_bytes(b"x")
   groups={"go":{"x":{"sha256":hashlib.sha256(b"x").hexdigest(),"size":1,"executable":False}}}
   args=(groups,{"go":source},{"go":1})
   real_close=os.close;real_create=os.memfd_create;fds=[]
   def create(*a,**k):
    fd=real_create(*a,**k);fds.append(fd);return fd
   def close(fd):
    if fd in fds:raise CloseNotAttempted("before syscall")
    return real_close(fd)
   with patch.object(os,"memfd_create",side_effect=create),patch.object(os,"pwrite",side_effect=OSError("write")),patch.object(os,"close",side_effect=close):
    with self.assertRaises(OSError):m.build_store(*args,{"go":b"a"})
   self.assertEqual(m._budget.snapshot()["pendingCleanup"],1)
   m.reap();self.assertEqual(m._budget.used,0)
   foreign=SealedStore(*args,Budget(8192),{"go":b"a"})
   with patch("executor_authority.verify_historical_metadata"),patch("unified_executor.hashlib.sha256") as digest:
    digest.return_value.hexdigest.return_value=m._digest
    with self.assertRaisesRegex(ValueError,"foreign budget"):m.install(foreign)
   foreign.close()
   first=m.build_store(*args,{"go":b"a"});second=m.build_store(*args,{"go":b"a"})
   with patch("executor_authority.verify_historical_metadata"),patch("unified_executor.hashlib.sha256") as digest:
    digest.return_value.hexdigest.return_value=m._digest
    old=m.install(first)
    with m._manager.borrow(old):
     new=m.install(second)
     self.assertEqual(m._budget.used,first.size+second.size)
     with self.assertRaises(ValueError):m._manager.borrow(old)
   other=ExecutorManager.from_authority(d,p,hashlib.sha256(raw).hexdigest())
   self.assertIs(other._budget,m._budget)
   unused=m.build_store(*args,{"go":b"a"})
   external=other.build_store(*args,{"go":b"a"})
   with patch("executor_authority.verify_historical_metadata"),patch("unified_executor.hashlib.sha256") as digest:
    digest.return_value.hexdigest.return_value=m._digest
    with self.assertRaisesRegex(ValueError,"unregistered"):m.install(external)
   m.close();m.reap();self.assertIsNone(unused._fd)
   self.assertEqual(m._budget.used,external.size)
   other.close();self.assertEqual(m._budget.used,0)
   with self.assertRaisesRegex(ValueError,"closing"):m.build_store(*args,{"go":b"a"})
if __name__=="__main__":unittest.main()
