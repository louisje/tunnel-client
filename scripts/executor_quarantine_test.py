import unittest
from unittest.mock import patch,MagicMock
from unified_executor import ProcessPending,run
class Tests(unittest.TestCase):
 def test_legacy(self):
  with self.assertRaisesRegex(ValueError,"legacy invocation denied"):run(None,None,None,None,None,None)
 def test_pending(self):
  p=MagicMock();p.poll.side_effect=[None,0];q=ProcessPending(p)
  self.assertFalse(q.reap())
  with patch("unified_executor.os.killpg",side_effect=ProcessLookupError):self.assertTrue(q.reap())
  p.stdout.close.assert_called_once();p.stderr.close.assert_called_once()
if __name__=="__main__":unittest.main()
