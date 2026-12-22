import json
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

from final_build_provenance import FinalAuthorization, canonical, sha
from release_matrix_admission import (ReleaseAdmission, admit_source, load_policy, workflow_matrix,
    go_view_digest, WORKFLOW, COMPANIONS, PLATFORMS, FLAVORS, release_outputs)
import build_provenance as bp
import adminui_provenance as ui
from isolated_build import BuildExecutor

ROOT = Path(__file__).resolve().parent.parent


class ReleaseMatrixTests(unittest.TestCase):
    def fixture(self, flavor="runtime"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        files = {WORKFLOW: (ROOT/WORKFLOW).read_bytes(), "go.mod": b"module example",
                 "go.sum": b"", "package.json": b"{}",
                 "adminui/package.json": b"{}", "adminui/pnpm-lock.yaml": b"lock",
                 "adminui/pnpm-workspace.yaml": b"workspace",
                 "adminui/scripts/build.mjs": b"build", "adminui/vite.config.ts": b"vite",
                 "adminui/index.prod.html": b"html"}
        for name in ui.ASSETS: files["pkg/adminui/assets/"+name] = name.encode()
        for name in COMPANIONS.values(): files[name] = (ROOT/name).read_bytes()
        for name, data in files.items():
            p = root/name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
        head = "a"*40
        entries = [dict(path=n, sha256=sha(v), executable=False, tracked=True) for n,v in sorted(files.items())]
        source = canonical(dict(schemaVersion=1, head=head, dirty=False, release=True,
                                excludedUntracked=[], files=entries))
        views = dict(files={"src":{n:dict(sha256=sha(v), executable=False) for n,v in files.items()},
                             "go":{"bin/go":dict(sha256=sha(b"go"), executable=True)}, "modules":{}},
                     directories={"src":[],"go":[],"modules":[]}, origins={"src":"s","go":"g","modules":"m"})
        build = dict(sourceSHA256=sha(source), flavor=flavor, target=bp.TARGETS[flavor],
                     toolchain=dict(version="go1.27.5"),effective=dict(GOOS="linux",GOARCH="arm64"))
        closure = dict(sourceSHA256=sha(source), flavor=flavor, buildSHA256=sha(canonical(build)))
        receipt = canonical(dict(schemaVersion=1, head=head, flavor=flavor, sourceSHA256=sha(source),
            viewsSHA256=sha(canonical(views)), buildSHA256=sha(canonical(build)),
            closureSHA256=sha(canonical(closure)), build=build, closure=closure))
        gen=object()
        auth=FinalAuthorization(gen,source,canonical(views),receipt,sha(receipt))
        ui_raw = canonical(ui.asset_manifest(root/"pkg/adminui/assets", source,
            ui.source_inputs(root,source), {"node":"fixture","pnpm":"fixture"})) if flavor=="full" else None
        manifest = files[COMPANIONS[flavor]] if flavor in COMPANIONS else None
        binary = b"companion fixture" if manifest else None
        record = None
        if manifest:
            m=json.loads(manifest)
            record=canonical(dict(schemaVersion=1,platform="linux/arm64",manifestSHA256=sha(manifest),
                binarySHA256=sha(binary),modulePath=m["module_path"],moduleVersion=m["module_version"],
                moduleSum=m["module_sum"],goModSum=m["go_mod_sum"]))
        policy = canonical(dict(schemaVersion=1,sourceSHA256=sha(source),head=head,
            workflowSHA256=sha(files[WORKFLOW]),platform="linux/arm64",flavor=flavor,
            goViewSHA256=go_view_digest(views),buildSHA256=sha(canonical(build)),
            closureSHA256=sha(canonical(closure)),uiSHA256=sha(ui_raw) if ui_raw else None,
            companionSHA256=sha(binary) if binary else None,
            companionManifestSHA256=sha(manifest) if manifest else None,
            companionRecordSHA256=sha(record) if record else None))
        return root, gen, auth, ReleaseAdmission(policy,sha(policy),ui_raw,binary,manifest,record)

    def test_workflow_matrix(self):
        raw=(ROOT/WORKFLOW).read_bytes()
        self.assertEqual(set(workflow_matrix(raw)), {(p,f) for p in PLATFORMS for f in FLAVORS})
        with self.assertRaises(ValueError): workflow_matrix(raw.replace(b"windows",b"invalid"))

    def test_all_flavors(self):
        for flavor in FLAVORS:
            with self.subTest(flavor=flavor):
                root,gen,auth,admission=self.fixture(flavor)
                self.assertEqual(admission.check(auth,gen,(root,))["flavor"],flavor)

    def test_pin_and_generation(self):
        root,gen,auth,a=self.fixture()
        with self.assertRaises(ValueError): load_policy(a.policy,"0"*64)
        with self.assertRaises(ValueError): a.check(auth,object(),(root,))

    def test_dirty_and_source_pin(self):
        root,gen,auth,a=self.fixture()
        for changed in (dict(dirty=True),dict(release=False),dict(excludedUntracked=["x"])):
            source=json.loads(auth.source);source.update(changed)
            raw=canonical(source);r=json.loads(auth.receipt);r["sourceSHA256"]=sha(raw)
            # A replaced source cannot match the independently pinned policy.
            with self.assertRaises(ValueError): a.check(replace(auth,source=raw),gen,(root,))

    def test_ui_replacement(self):
        root,gen,auth,a=self.fixture("full")
        (root/"pkg/adminui/assets/app.js").write_bytes(b"replacement")
        with self.assertRaises(ValueError): a.check(auth,gen,(root,))
        with self.assertRaises(ValueError): replace(a,ui_record=a.ui_record+b" ").check(auth,gen)

    def test_companion_replacement(self):
        root,gen,auth,a=self.fixture("runtime-cloudflared")
        for kw in ({"companion":b"replacement"},{"companion_manifest":a.companion_manifest+b" "},
                   {"companion_record":a.companion_record+b" "}):
            with self.assertRaises(ValueError): replace(a,**kw).check(auth,gen,(root,))
        (root/COMPANIONS["runtime-cloudflared"]).write_bytes(b"replacement")
        with self.assertRaises(ValueError): a.check(auth,gen,(root,))

    def test_wrong_build_and_platform(self):
        root,gen,auth,a=self.fixture()
        for key,value in (("buildSHA256","1"*64),("closureSHA256","2"*64),("platform","linux/amd64")):
            p=json.loads(a.policy);p[key]=value;raw=canonical(p)
            with self.assertRaises(ValueError): replace(a,policy=raw,policy_pin=sha(raw)).check(auth,gen)

    def test_output_transaction(self):
        root,gen,auth,a=self.fixture("runtime-cloudflared")
        result=dict(binary=b"verified",binarySHA256=sha(b"verified"),receipt=auth.receipt,build=canonical(json.loads(auth.receipt)["build"]),version="fixture")
        files=release_outputs(a,auth,gen,result)
        self.assertEqual(files["cloudflared"],a.companion)
        self.assertEqual(files["tunnel-client-runtime-cloudflared"],b"verified")
        for changes in (dict(binary=b"replaced"),dict(receipt=b"other")):
            with self.assertRaises(ValueError): release_outputs(a,auth,gen,dict(result,**changes))

    def test_executable_target_uses_build_receipt(self):
        root,gen,auth,admission=self.fixture()
        with patch("release_matrix_admission.disk_host"):
            self.assertEqual(admission.executable_target(auth,gen)["platform"],"linux/arm64")

    def test_release_requires_disk(self):
        root,gen,auth,a=self.fixture()
        executor=BuildExecutor.__new__(BuildExecutor);executor._scratch_provider=None
        with patch.object(ReleaseAdmission,"executable_target",return_value={"flavor":"runtime"}):
            with self.assertRaises(ValueError): executor.execute_release(gen,auth,a,source_root=root)
        with self.assertRaises(ValueError): executor.execute_release(gen,auth,None,source_root=root)

    def test_real_dirty_source_rejected(self):
        root,gen,auth,a=self.fixture()
        with self.assertRaises(ValueError): admit_source(ROOT,auth.source,a.policy,a.policy_pin)


if __name__ == "__main__": unittest.main()
