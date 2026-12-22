import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import release_matrix_admission_test as fixtures
from release_auxiliary import node_pin, sealed_views, build_auxiliary, view_receipt
from release_matrix_admission import ReleaseAdmission
from final_build_provenance import sha
from source_provenance import canonical
from toolchain_storage import Budget


class AuxiliaryTests(unittest.TestCase):
    def test_node_pin(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/"package.json").write_text('{"engines":{"node":"22.23.3"}}')
            self.assertEqual(node_pin(root,"v22.23.3"),"22.23.3")
            with self.assertRaises(ValueError): node_pin(root,"v22.23.5")

    def test_view_pin_before_mount(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/"file").write_bytes(b"input")
            raw=view_receipt(root)
            with self.assertRaises(ValueError):
                with sealed_views({"src":root},{"src":raw},{"src":"0"*64},root,Budget(480*1024**2)):
                    self.fail("untrusted view mounted")

    def test_plan_pin_before_source(self):
        with self.assertRaises(ValueError):
            build_auxiliary(None,b"",b"{}", "0"*64,{}, {},None,None,
                zip_proof=b"",scratch=None,sealed_budget=None,workspace_budget=None)

    def test_companion_proof_binding(self):
        root,gen,auth,a=fixtures.ReleaseMatrixTests.fixture(self,"runtime-cloudflared")
        r=json.loads(auth.receipt)
        r["build"]["toolchain"]={"version":"go1.27.5"}
        r["buildSHA256"]=sha(canonical(r["build"]))
        r["closure"]["buildSHA256"]=r["buildSHA256"]
        r["closureSHA256"]=sha(canonical(r["closure"]))
        receipt=canonical(r);auth=replace(auth,receipt=receipt,pin=sha(receipt))
        policy=json.loads(a.policy)
        policy.update(buildSHA256=r["buildSHA256"],closureSHA256=r["closureSHA256"])
        manifest=json.loads(a.companion_manifest)
        closure=canonical({"schemaVersion":1,"packages":{manifest["package_path"]: {}},"modules":{},"replacements":{}})
        metadata=("path\t"+manifest["package_path"]).encode()
        build=dict(schemaVersion=1,sourceSHA256=policy["sourceSHA256"],
            goViewSHA256=policy["goViewSHA256"],effective=dict(GOVERSION="go1.27.5",
            GOOS="linux",GOARCH="arm64",CGO_ENABLED="0",GOFLAGS="",GOWORK="off",
            GOTOOLCHAIN="local",GOENV="",GOEXPERIMENT=""),flags=["-p=1","-mod=readonly","-trimpath","-buildvcs=false"],
            package=manifest["package_path"],module=manifest["module_path"]+"@"+manifest["module_version"],
            closureSHA256=sha(closure),metadataSHA256=sha(metadata),
            versionOutput=manifest["version"],binarySHA256=policy["companionSHA256"])
        record=json.loads(a.companion_record);record.update(schemaVersion=2,build=build)
        raw=canonical(record);policy["companionRecordSHA256"]=sha(raw)
        p=canonical(policy)
        a=replace(a,policy=p,policy_pin=sha(p),companion_record=raw,
                  companion_closure=closure,companion_metadata=metadata)
        self.assertEqual(a.check(auth,gen,(root,))["flavor"],"runtime-cloudflared")
        for changes in (dict(companion_closure=closure+b" "),dict(companion_metadata=b"other")):
            with self.assertRaises(ValueError): replace(a,**changes).check(auth,gen,(root,))
        with self.assertRaises(ValueError):
            replace(a,companion_closure=None,companion_metadata=None).check(auth,gen)


if __name__=="__main__": unittest.main()
