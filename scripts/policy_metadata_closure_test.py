import unittest
from policy_metadata_closure import encode,required
class ClosureTest(unittest.TestCase):
    def test_binding(self):
        p={"name":"a","versions":{"1":{"name":"a","version":"1","dist":{"integrity":"sha512-x"}}},"time":{"1":"2020-01-01"}}
        self.assertIn(b"sha512-x",encode(p,{"1":"sha512-x"}))
        with self.assertRaises(ValueError):encode(p,{"1":"sha512-y"})
        with self.assertRaises(KeyError):encode(p,{"2":"sha512-x"})
        p["time"]={}
        with self.assertRaises(ValueError):encode(p,{"1":"sha512-x"})
    def test_optional(self):
        self.assertEqual(required("packages:\n  a@1:\n    resolution: {integrity: sha512-x}\n    os: [win32]\n"),{"a":{"1":"sha512-x"}})
