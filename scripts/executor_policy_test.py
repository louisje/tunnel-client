import unittest,tempfile,hashlib
from unittest.mock import patch
from unified_executor import ExecutorManager
from executor_authority import historical_policy
from source_provenance import canonical
from pathlib import Path
class Store:
 metadata=b"manifest"
 def close(self):pass
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.digest=hashlib.sha256(Store.metadata).hexdigest()
 def manager(self,diagnostic=True):
  raw=canonical(dict(schemaVersion=1,**dict(historical_policy(),diagnostic=diagnostic)))
  p=Path(self.tmp.name)/"policy";p.write_bytes(raw);p.chmod(0o444)
  return ExecutorManager.from_authority(self.tmp.name,p,hashlib.sha256(raw).hexdigest())

 def test_pin(self):
  with self.assertRaises(ValueError):self.manager(False)
 def test_digest(self):
  m=self.manager();s=Store();s.metadata=b"bad"
  with self.assertRaises(ValueError):m.install(s)
 def test_admission(self):
  m=self.manager();t=object()
  with self.assertRaises(ValueError):m.execute(t,"shell")
  with patch("unified_executor._run",return_value=b"wrong"):
   with self.assertRaises(ValueError):m.execute(t,"go")
  m.close()
if __name__=="__main__":unittest.main()
