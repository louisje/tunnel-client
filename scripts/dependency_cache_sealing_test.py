import tempfile,unittest,hashlib
from pathlib import Path
from dependency_cache_sealing import inventory,admit
from source_provenance import canonical
from toolchain_storage import Budget
class CacheAdmissionTest(unittest.TestCase):
    def test_pin_and_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);f=p/"blob";f.write_bytes(b"valid")
            roots={"deps":p};raw=canonical({"deps":inventory(p)});pin=hashlib.sha256(raw).hexdigest();b=Budget(4096)
            with self.assertRaises(ValueError):admit(roots,raw,"0"*64,b)
            f.write_bytes(b"bad")
            with self.assertRaises(ValueError):admit(roots,raw,pin,b)
            self.assertEqual(b.used,0)
            f.write_bytes(b"valid");s=admit(roots,raw,pin,b)
            f.write_bytes(b"changed");self.assertEqual(s.read("deps","blob"),b"valid")
            s.close();self.assertEqual(b.used,0)
