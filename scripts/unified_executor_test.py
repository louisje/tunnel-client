import unittest,threading,hashlib
from unittest.mock import patch,MagicMock
from contextlib import contextmanager
from storage_lifecycle import Manager
from unified_executor import _run
class Store:
 metadata=b"manifest"
 def close(self):pass
class Tests(unittest.TestCase):
 def setUp(self):
  self.m=Manager();self.o=self.m.replace(Store());self.digest=hashlib.sha256(Store.metadata).hexdigest()
 def invoke(self,**kw):
  args=dict(manager=self.m,generation=self.o.generation,digest=self.digest,target="/fake",kind="go",version="12.14.0");args.update(kw);return _run(**args)
 def test_stale(self):
  self.m.replace(Store())
  with patch("unified_executor.mount_owner") as mount:
   with self.assertRaises(ValueError):self.invoke()
   mount.assert_not_called()
 def test_digest(self):
  with patch("unified_executor.mount_owner") as mount:
   with self.assertRaises(ValueError):self.invoke(digest="bad")
   mount.assert_not_called()
 def test_invalid_version(self):
  with self.assertRaises(ValueError):self.invoke(version="../host")
 def test_cancel_and_crash(self):
  @contextmanager
  def mount(*args):yield 123
  @contextmanager
  def filtered(args):yield args,()
  for cancel,crash in ((True,False),(False,True)):
   event=threading.Event()
   if cancel:event.set()
   proc=MagicMock();proc.returncode=None;proc.poll.return_value=0
   with patch("unified_executor.mount_owner",mount),patch("unified_executor.filtered_command",filtered),patch("unified_executor.subprocess.Popen") as pop,patch("unified_executor.os.waitid",return_value=object() if crash else None),patch("unified_executor.os.killpg") as kill:
    pop.return_value=proc
    kill.side_effect=[None,ProcessLookupError()]
    with self.assertRaisesRegex(RuntimeError,"cancelled" if cancel else "daemon exited"):self.invoke(cancel=event)
    self.assertEqual(kill.call_count,2);proc.wait.assert_called_once_with(timeout=2)
   self.assertEqual(self.o._borrowers,0)
if __name__=="__main__":unittest.main()
