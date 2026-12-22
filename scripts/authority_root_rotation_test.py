import tempfile,unittest,subprocess
from pathlib import Path
import external_artifact_authority as ea
from authority_key_generation import rotation_bytes
from external_authority_fixture import actual,RID

class RootRotationTest(unittest.TestCase):
    def test_rotation(self):
        e=Path(Path('/tmp/tunnel-l65c-final.latest').read_text().strip())
        helper=e/'helper';pin=(e/'helper-pin').read_text().strip();signer=e/'signer'
        old,new=[subprocess.check_output([str(signer),k,'public']) for k in ('root','next')]
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);db=p/'registry'
            def sign(k,raw,domain=None):
                f=p/'payload';f.write_bytes(raw)
                return subprocess.check_output([str(signer),k,str(f)]+([domain] if domain else []))
            ea.provision(db,RID,old,pin)
            l=ea.Ledger(db,RID,old,helper,pin)
            expected,inputs=actual()
            grant=ea.grant_bytes(RID,expected,pin);l.register(grant,sign('root',grant))
            raw=rotation_bytes(RID,0,old,new)
            a,b=sign('root',raw,'rotation'),sign('next',raw,'rotation')
            with self.assertRaises(ValueError):ea.rotate_root(l,0,new,a,a)
            ea.rotate_root(l,0,new,a,b)
            with self.assertRaises(ValueError):l.accept(expected.challenge,inputs)
            l=ea.Ledger(db,RID,new,helper,pin)
            with self.assertRaisesRegex(ValueError,'replay'):l.accept(expected.challenge,inputs)
            with self.assertRaisesRegex(ValueError,'already registered'):l.register(grant,sign('next',grant))
            raw=rotation_bytes(RID,1,new,old)
            with self.assertRaisesRegex(ValueError,'reuse'):ea.rotate_root(l,1,old,sign('next',raw,'rotation'),sign('root',raw,'rotation'))
