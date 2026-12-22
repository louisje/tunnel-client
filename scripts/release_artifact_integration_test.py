"""Targeted negative fixtures for release admission and detached chains."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from release_artifact_integration import admit, snapshot, read, sha
from release_chain_verifier import verify
from release_effective_config_fixture import verify_proof
from source_provenance import canonical

BASE=Path(os.environ["RELEASE_ARTIFACT_FIXTURE"]).resolve()
ROOTS={"runtime":Path("/tmp/tunnel-release-evidence.ni7i87b9/disk-build"),
       "runtime-cloudflared":Path("/tmp/tunnel-release-provision.RrYGAurr/evidence/runtime-cloudflared"),
       "full":Path("/tmp/tunnel-release-provision.RrYGAurr/evidence/full")}

def pins(f):
    return read(BASE/(f+".pins.json")), (BASE/(f+".pin")).read_text().strip()

class ReleaseArtifactIntegrationTest(unittest.TestCase):
    def test_approved_inputs(self):
        for f,root in ROOTS.items():
            with self.subTest(flavor=f): admit(root,f,*pins(f))

    def test_wrong_independent_pin(self):
        raw,_=pins("full")
        with self.assertRaisesRegex(ValueError,"independent pin"):
            admit(ROOTS["full"],"full",raw,"1"*64)

    def test_cross_flavor(self):
        for f in ROOTS:
            other=next(k for k in ROOTS if k!=f)
            with self.subTest(flavor=f), self.assertRaisesRegex(ValueError,"cross-flavor"):
                admit(ROOTS[f],f,*pins(other))

    def test_rebound_output_and_views(self):
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            target=Path(tmp)/"copy"
            shutil.copytree(ROOTS["full"],target,copy_function=os.link)
            for name,field in (("output.json","binarySHA256"),("views.json","origins")):
                p=target/name
                original=read(p); obj=json.loads(original)
                if field=="origins": obj[field]["src"]="1"*64
                else: obj[field]="1"*64
                p.unlink();p.write_bytes(canonical(obj))
                raw=canonical(snapshot(target,"full"))
                with self.subTest(name=name), self.assertRaisesRegex(ValueError,"binding|transaction"):
                    admit(target,"full",raw,sha(raw))
                p.unlink();p.write_bytes(original)

    def test_actual_effective_config_required(self):
        for f,root in ROOTS.items():
            binary_pin=json.loads(pins(f)[0])["runtime"]
            with self.subTest(flavor=f), self.assertRaisesRegex(ValueError,"actual effective config"):
                verify_proof(BASE/f,f,binary_pin)
        raw,pin=pins("full")
        key=bytes.fromhex((BASE/"fixture-receipt-key.hex").read_text().strip())
        chain_pin=(BASE/"full.chain.pin").read_text().strip()
        with self.assertRaisesRegex(ValueError,"actual effective config"):
            verify(ROOTS["full"],"full",raw,pin,BASE/"full",chain_pin,key)

    def test_effective_proof_positive_and_tamper(self):
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            p=Path(tmp); signed=canonical({"record":{"config":{"flavor":"full"},"config_sha256":"2"*64}})
            stdout=canonical({"record":{"flavor":"full"},"sha256":"2"*64})
            for name,raw in (("signed-config.json",signed),("diagnostic.stdout",stdout),
                             ("diagnostic.stderr",b""),("diagnostic-help.txt",b"--effective-config")):
                (p/name).write_bytes(raw)
            proof=dict(schemaVersion=1,flavor="full",status="passed",binarySHA256="1"*64,
                signedConfigSHA256=sha(signed),stdoutSHA256=sha(stdout),stderrSHA256=sha(b""),
                helpSHA256=sha(b"--effective-config"),supported=True,exitCode=0)
            (p/"effective-config-proof.json").write_bytes(canonical(proof))
            verify_proof(p,"full","1"*64)
            (p/"diagnostic.stdout").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError,"actual effective config"):
                verify_proof(p,"full","1"*64)

    def test_cross_flavor_signed_chain(self):
        f="full";raw,pin=pins(f)
        key=bytes.fromhex((BASE/"fixture-receipt-key.hex").read_text().strip())
        other_pin=(BASE/"runtime.chain.pin").read_text().strip()
        with self.assertRaisesRegex(ValueError,"changed after admission"):
            verify(ROOTS[f],f,raw,pin,BASE/f,other_pin,key)
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            target=Path(tmp)
            for name in ("release-chain.json","release-chain.sig"):
                shutil.copyfile(BASE/f/name,target/name)
            obj=json.loads(read(target/"release-chain.json"));obj["flavor"]="runtime"
            (target/"release-chain.json").write_bytes(canonical(obj))
            with self.assertRaisesRegex(ValueError,"signature rejected"):
                verify(ROOTS[f],f,raw,pin,target,sha(read(target/"release-chain.json")),key)

if __name__=="__main__": unittest.main(verbosity=2)
