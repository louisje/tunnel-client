import tempfile
import unittest
from pathlib import Path
import subprocess
from authority_checkpoint_store import CheckpointStore
from authority_key_generation import KeyGeneration,rotation_bytes,verify
from source_provenance import canonical
from archive_provenance import digest

class GenerationTest(unittest.TestCase):
    def test_real_rotation(self):
        e=Path('/tmp/tunnel-l65c-final.latest').read_text().strip()
        e=Path(e); helper=e/'helper'; pin=(e/'helper-pin').read_text().strip()
        signer=e/'signer'
        old=subprocess.check_output([str(signer),'root','public'])
        new=subprocess.check_output([str(signer),'next','public'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); db=p/'external'
            def sign(key,raw,domain):
                f=p/'payload'; f.write_bytes(raw)
                return subprocess.check_output([str(signer),key,str(f),domain])
            rid,before,after,challenge,record=[digest(bytes([n])) for n in range(1,6)]
            CheckpointStore.provision(db,rid,before)
            def store():
                return CheckpointStore(db,rid,lambda r:sign('collector',r,'receipt'),lambda _:True,helper_path=helper,helper_pin=pin)
            s=store(); k=KeyGeneration(s,helper,pin); k.initialize(old)
            raw=rotation_bytes(rid,0,old,new)
            a,b=sign('root',raw,'rotation'),sign('next',raw,'rotation')
            with self.assertRaisesRegex(ValueError,'signature rejected'):k.rotate(0,old,new,a,a)
            k.rotate(0,old,new,a,b)
            s=store(); k=KeyGeneration(s,helper,pin)
            with self.assertRaisesRegex(ValueError,'CAS'):k.rotate(0,old,new,a,b)
            r=dict(schemaVersion=1,registryID=rid,challenge=challenge,recordSHA256=record,beforeSHA256=before,afterSHA256=after)
            receipt=canonical(r); payload=canonical(dict(schemaVersion=1,generation=1,receipt=r))
            with self.assertRaisesRegex(ValueError,'signature rejected'):s.advance(receipt,generation=1,signature=sign('root',payload,'transition'))
            s.require(rid,before)
            sig=s.advance(receipt,generation=1,signature=sign('next',payload,'transition'))
            collector=subprocess.check_output([str(signer),'collector','public'])
            verify(k.helper,collector,receipt,sig,'receipt')
            with self.assertRaisesRegex(ValueError,'signature rejected'):verify(k.helper,collector,receipt,sig,'transition')
            raw=rotation_bytes(rid,1,new,old)
            with self.assertRaisesRegex(ValueError,"reuse rejected"):k.rotate(1,new,old,sign("next",raw,"rotation"),sign("root",raw,"rotation"))
            s.retire(after)
            with self.assertRaisesRegex(ValueError,'CAS'):k.rotate(1,new,old,sign('next',raw,'rotation'),sign('root',raw,'rotation'))
