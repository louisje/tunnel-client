import unittest,tempfile
from pathlib import Path
from workspace_accounting import Workspace,Budget
class WorkspaceTest(unittest.TestCase):
    def test_capacity(self):
        with tempfile.TemporaryDirectory() as d:
            b=Budget(10);w=Workspace(Path(d)/"w",b,10)
            with self.assertRaises(ValueError):Workspace(Path(d)/"other",b,1)
            (w.root/"file").write_bytes(b"x"*11)
            with self.assertRaises(ValueError):w.audit()
            self.assertEqual(b.used,10);w.close();self.assertEqual(b.used,0)

    def test_cleanup_failure_retains_reservation(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            b=Budget(10);w=Workspace(Path(d)/"w",b,10)
            with patch("shutil.rmtree",side_effect=PermissionError("injected")):
                with self.assertRaises(PermissionError):w.close()
            self.assertEqual(b.used,10)
            w.close()
            self.assertEqual(b.used,0)

    def test_cleanup_already_removed(self):
        with tempfile.TemporaryDirectory() as d:
            b=Budget(10);w=Workspace(Path(d)/"w",b,10)
            w.root.rmdir()
            w.close()
            self.assertEqual(b.used,0)

    def test_namespace_rejection_before_reservation(self):
        from unittest.mock import patch
        from workspace_accounting import HardWorkspace
        with tempfile.TemporaryDirectory() as d:
            b=Budget(1048576)
            with patch("os.geteuid",return_value=1000):
                with self.assertRaisesRegex(ValueError,"private user namespace"):
                    HardWorkspace(Path(d)/"w",b,1048576)
            self.assertEqual(b.used,0)
            self.assertFalse((Path(d)/"w").exists())

    def test_same_mount_namespace_rejected(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from workspace_accounting import HardWorkspace
        with tempfile.TemporaryDirectory() as d:
            b=Budget(1048576)
            with patch("os.geteuid",return_value=0),patch("pathlib.Path.read_text",return_value="0 1002 1"),patch("os.open",side_effect=[10,11]),patch("fcntl.ioctl",return_value=12),patch("os.close"),patch("os.fstat",side_effect=[SimpleNamespace(st_dev=1,st_ino=123),SimpleNamespace(st_dev=1,st_ino=124)]):
                with self.assertRaisesRegex(ValueError,"private mount namespace"):
                    HardWorkspace(Path(d)/"w",b,1048576)
            self.assertEqual(b.used,0)

    def test_namespace_ioctl_denial(self):
        from unittest.mock import patch
        from namespace_admission import attest
        with patch("os.geteuid",return_value=0),patch("pathlib.Path.read_text",return_value="0 1002 1"),patch("os.open",side_effect=[10,11]),patch("os.close") as close,patch("fcntl.ioctl",side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(ValueError,"attestation denied"):attest()
            self.assertEqual(close.call_count,2)
