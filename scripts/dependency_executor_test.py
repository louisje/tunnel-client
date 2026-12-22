import unittest,tempfile
from pathlib import Path
from dependency_executor import DependencyExecutor,_AUTHORITY_BUDGET
class AdmissionTest(unittest.TestCase):
    def test_denied(self):
        with self.assertRaises(ValueError):DependencyExecutor()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"manifest";p.write_text("{}")
            before=_AUTHORITY_BUDGET.used
            with self.assertRaises(ValueError):DependencyExecutor.from_authority(d,p,"0"*64)
            self.assertEqual(before,_AUTHORITY_BUDGET.used)
