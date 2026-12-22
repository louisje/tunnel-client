import unittest,os,hashlib
from trusted_launcher import seal,verify
from unified_executor import audit_command
class LauncherTest(unittest.TestCase):
    def test_sealed(self):
        data=b"fixture";digest=hashlib.sha256(data).hexdigest();fd=seal(data,digest)
        try:
            with self.assertRaises(PermissionError):os.pwrite(fd,b"x",0)
            with self.assertRaises(ValueError):verify(fd,"0"*64)
            self.assertIn(str(fd),audit_command(["bwrap","/target"],"/target",fd=fd,digest=digest))
        finally:os.close(fd)
    def test_unsealed(self):
        fd=os.memfd_create("bad",os.MFD_ALLOW_SEALING)
        try:
            with self.assertRaises(ValueError):verify(fd,"0"*64)
        finally:os.close(fd)
    def test_missing(self):
        with self.assertRaises(ValueError):audit_command(["bwrap","/target"],"/target")
    def test_manager_fd_lifecycle(self):
        import tempfile
        from pathlib import Path
        from executor_authority import historical_policy
        from source_provenance import canonical
        from unified_executor import ExecutorManager
        data=b"fixture";digest=hashlib.sha256(data).hexdigest();fd=seal(data,digest)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"policy";raw=canonical(dict(historical_policy(),schemaVersion=1,launcher_sha256=digest));p.write_bytes(raw);p.chmod(0o444)
            m=ExecutorManager.from_authority(d,p,hashlib.sha256(raw).hexdigest(),launcher_fd=fd)
            own=m._launcher_fd;os.close(fd);verify(own,digest);m.close();m.close()
            with self.assertRaises(OSError):os.fstat(own)
    def test_path_replacement(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"launcher";p.write_bytes(b"original")
            digest=hashlib.sha256(p.read_bytes()).hexdigest();fd=seal(p.read_bytes(),digest)
            try:
                q=Path(d)/"replacement";q.write_bytes(b"changed");q.replace(p)
                verify(fd,digest)
                self.assertEqual(os.pread(fd,8,0),b"original")
            finally:os.close(fd)
