"""Release matrix contracts, including cross-build verification boundaries."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from release_platform import Target, PLATFORMS, FLAVORS, build_host, verification_mode, verify_executable
from isolated_build import command
from final_build_provenance import FinalAuthorization, canonical, sha
import build_provenance as bp


def elf(arch):
    raw=bytearray(128)
    raw[:7]=b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHIQQQIHHHHHH",raw,16,2,{"amd64":62,"arm64":183}[arch],
                     1,0x1000,64,0,0,64,56,1,0,0,0)
    struct.pack_into("<IIQQQQQQ",raw,64,1,5,120,0x1000,0,8,8,1)
    return bytes(raw)


class ReleasePlatformTests(unittest.TestCase):
    def test_matrix_and_hosts(self):
        self.assertEqual(len(set(PLATFORMS)),6)
        self.assertEqual(len(PLATFORMS)*len(FLAVORS),18)
        arm=build_host("Linux","aarch64")
        self.assertEqual(verification_mode("linux/amd64",arm),"cross")
        self.assertEqual(verification_mode("linux/arm64",arm),"native")
        for p in PLATFORMS:
            t=Target(p)
            self.assertEqual(t.extension, ".exe" if t.goos=="windows" else "")
        for p in ("linux/x86_64","freebsd/amd64","linux/386",""):
            with self.assertRaises(ValueError): Target(p)
        with self.assertRaises(ValueError): build_host("Linux","unknown")

    def test_sandbox_target_is_not_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots=[Path(tmp)/n for n in ("src","go","modules","work")]
            for p in roots: p.mkdir()
            for platform in PLATFORMS:
                t=Target(platform)
                with patch("release_platform.disk_host",return_value=build_host("Linux","aarch64")):
                    # The backend validates the host independently of GOOS/GOARCH.
                    args=command(*roots,record={"flavor":"runtime","toolchain":{"version":"go1.27.5"},"flags":list(bp.FLAGS),"effective":{
                        "GOOS":t.goos,"GOARCH":t.goarch}},head="a"*40)
                for key,value in (("GOOS",t.goos),("GOARCH",t.goarch),("GOPROXY","off")):
                    i=next(i for i in range(len(args)-2) if args[i:i+2]==["--setenv",key])
                    self.assertEqual(args[i+2],value)
                self.assertIn("--unshare-net",args)
            with self.assertRaises(ValueError):
                command(*roots,record={"flavor":"runtime","toolchain":{"version":"go1.27.5"},"flags":list(bp.FLAGS),"effective":{"GOOS":"linux","GOARCH":"386"}},head="a"*40)

    def test_executable_identity(self):
        for arch in ("amd64","arm64"):
            self.assertEqual(verify_executable(elf(arch),"linux/"+arch)["needed"],[])
            other="arm64" if arch=="amd64" else "amd64"
            with self.assertRaises(ValueError): verify_executable(elf(arch),"linux/"+other)
        for p in PLATFORMS:
            with self.assertRaises(ValueError): verify_executable(b"invalid",p)

    def test_all_target_admissions_and_cross_receipts(self):
        from dataclasses import replace
        import release_matrix_admission_test as fixtures
        from release_matrix_admission import release_outputs
        for platform in PLATFORMS:
            for flavor in FLAVORS:
                root,gen,auth,admission=fixtures.ReleaseMatrixTests.fixture(self,flavor)
                r=json.loads(auth.receipt)
                t=Target(platform)
                r["build"]["effective"].update(GOOS=t.goos,GOARCH=t.goarch)
                r["build"]["toolchain"]["host"]="linux/arm64"
                r["buildSHA256"]=sha(canonical(r["build"]))
                r["closure"]["buildSHA256"]=r["buildSHA256"]
                r["closureSHA256"]=sha(canonical(r["closure"]))
                receipt=canonical(r)
                auth=replace(auth,receipt=receipt,pin=sha(receipt))
                policy=json.loads(admission.policy)
                policy.update(platform=platform,buildSHA256=r["buildSHA256"],closureSHA256=r["closureSHA256"])
                if admission.companion_record:
                    companion=json.loads(admission.companion_record)
                    companion["platform"]=platform
                    raw=canonical(companion)
                    admission=replace(admission,companion_record=raw)
                    policy["companionRecordSHA256"]=sha(raw)
                raw=canonical(policy)
                admission=replace(admission,policy=raw,policy_pin=sha(raw))
                self.assertEqual(admission.check(auth,gen,(root,))["platform"],platform)
                if platform!="linux/arm64":
                    result=dict(binary=b"candidate",binarySHA256=sha(b"candidate"),receipt=receipt,
                        build=canonical(r["build"]),version=None,verification="cross-metadata-only")
                    files=release_outputs(admission,auth,gen,result)
                    self.assertEqual(json.loads(files["release-evidence.json"])["verification"],
                                     "cross-metadata-only")
                    with self.assertRaises(ValueError):
                        release_outputs(admission,auth,gen,dict(result,version="claimed",verification="native"))
                wrong=json.loads(admission.policy);wrong["platform"]=next(x for x in PLATFORMS if x!=platform)
                raw=canonical(wrong)
                with self.assertRaises(ValueError):
                    replace(admission,policy=raw,policy_pin=sha(raw)).check(auth,gen)

    def test_pe_and_macho_machine(self):
        for arch,cpu in (("amd64",0x01000007),("arm64",0x0100000c)):
            macho=bytearray(64)
            struct.pack_into("<IIIIII",macho,0,0xfeedfacf,cpu,0,2,1,8)
            verify_executable(macho,"darwin/"+arch)
            pe=bytearray(128);pe[:2]=b"MZ"
            struct.pack_into("<I",pe,60,64);pe[64:68]=b"PE\0\0"
            struct.pack_into("<H",pe,68,{"amd64":0x8664,"arm64":0xaa64}[arch])
            struct.pack_into("<H",pe,88,0x20b)
            verify_executable(pe,"windows/"+arch)
            other="arm64" if arch=="amd64" else "amd64"
            with self.assertRaises(ValueError): verify_executable(macho,"darwin/"+other)
            with self.assertRaises(ValueError): verify_executable(pe,"windows/"+other)

    def test_wrong_toolchain_host_rejected(self):
        from final_build_provenance import build_inputs
        def go(roots,cache,*args,target):
            if "GOHOSTOS" in args:
                return json.dumps(dict(GOHOSTOS="linux",GOHOSTARCH="amd64"))
            return json.dumps(dict(GOOS="linux",GOARCH="amd64"))
        with patch("final_build_provenance.source_binding",return_value={}), \
             patch("final_build_provenance.decode",return_value={"files":{"src":{}}}), \
             patch("final_build_provenance.disk_host",return_value=build_host("Linux","aarch64")), \
             patch("final_build_provenance.sandbox_go",side_effect=go):
            with self.assertRaisesRegex(ValueError,"host mismatch"):
                build_inputs(("/src","/go","/modules"),b"",b"","a"*40,"runtime","/cache",
                             target="linux/amd64")

    def test_cross_config_execution_blocked(self):
        from release_effective_config_fixture import collect
        build=dict(effective=dict(GOOS="linux",GOARCH="amd64"),
                   toolchain=dict(host="linux/arm64"))
        with patch("release_effective_config_fixture.admit",return_value=({},build,{},{})), \
             patch("release_effective_config_fixture.run_sealed",side_effect=AssertionError("executed")):
            with self.assertRaisesRegex(ValueError,"native effective config"):
                collect(None,"runtime",b"","",None)

    def test_cross_output_never_executes(self):
        record=dict(flavor="runtime",target=bp.TARGETS["runtime"],
            toolchain=dict(version="go1.27.5",host="linux/arm64"),
            flags=list(bp.FLAGS),effective=dict(GOOS="linux",GOARCH="amd64",GOAMD64="v1"))
        meta=("app: go1.27.5\n\tpath\tgithub.com/openai/tunnel-client/cmd/client-runtime\n"
              "\tbuild\tGOOS=linux\n\tbuild\tGOARCH=amd64\n\tbuild\tGOAMD64=v1\n"
              "\tbuild\tCGO_ENABLED=0\n\tbuild\t-trimpath=true\n"
              "\tbuild\t-buildmode=exe\n\tbuild\t-compiler=gc\n")
        receipt=canonical(dict(build=record,head="a"*40))
        auth=FinalAuthorization(object(),b"",b"",receipt,sha(receipt))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"app";path.write_bytes(elf("amd64"))
            with patch("final_build_provenance.disk_host",return_value=build_host("Linux","aarch64")), \
                 patch("final_build_provenance.sandbox_go",return_value=meta), \
                 patch("subprocess.check_output",side_effect=AssertionError("target execution")):
                result=auth.verify_output(path,())
            self.assertIsNone(result["version"])
            self.assertEqual(result["verification"],"cross-metadata-only")
            self.assertEqual(result["binarySHA256"],sha(path.read_bytes()))
            path.write_bytes(elf("arm64"))
            with patch("final_build_provenance.disk_host",return_value=build_host("Linux","aarch64")), \
                 patch("final_build_provenance.sandbox_go",return_value=meta):
                with self.assertRaises(ValueError): auth.verify_output(path,())

if __name__=="__main__": unittest.main()
