import unittest,json
from dependency_capacity import project
class ProjectionTest(unittest.TestCase):
    def test_projection(self):
        a=b'{"version":"1"}';b=b'{"version":"2"}';m=json.dumps({"versions":[["1",0,len(a)],["2",len(a),len(b)]],"time":{"1":"x"}}).encode()
        raw=b"pnpm-meta-v1 2 %d\n"%len(m)+b"{}"+m+a+b
        result=project(raw,{"2"});self.assertTrue(result.endswith(b));self.assertNotIn(a,result)
        with self.assertRaises(ValueError):project(raw,{"3"})
    def test_policy_binding(self):
        import hashlib
        from dependency_capacity import verify_projection
        a=b'{"version":"1","dist":{"integrity":"sha512-original"}}'
        m=json.dumps({"versions":[["1",0,len(a)]],"time":{"1":"2020-01-01"}}).encode()
        raw=b"pnpm-meta-v1 2 %d\n"%len(m)+b"{}"+m+a
        projected=project(raw,{"1"});pin=hashlib.sha256(raw).hexdigest()
        verify_projection(raw,projected,{"1"},pin)
        for bad in (projected.replace(b"2020",b"2021"),projected.replace(b"original",b"tampered"),projected.replace(b'"version":"1"',b'"version":"2"')):
            with self.assertRaises(ValueError):verify_projection(raw,bad,{"1"},pin)
        with self.assertRaises(ValueError):verify_projection(raw,projected,{"2"},pin)
        with self.assertRaises(ValueError):verify_projection(raw+b"x",projected,{"1"},pin)
