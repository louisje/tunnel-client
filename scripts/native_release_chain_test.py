import json
from pathlib import Path
import tempfile
import unittest

from final_build_provenance import sha
from native_release_chain import native_evidence, attestation_bytes
from release_platform import recorded_mode
from source_provenance import canonical


class NativeReleaseChainTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bundle = self.root / "bundle"
        self.native = self.bundle / "native"
        self.native.mkdir(parents=True)
        self.build = dict(flavor="runtime", flags=["-trimpath"], toolchain=dict(
            version="go1.27.5", host="linux/arm64"), effective=dict(GOOS="linux", GOARCH="amd64"))
        self.policy = dict(platform="linux/amd64", head="a"*40, companionSHA256=None)
        self.pin, self.transfer, self.binary = "1"*64, "2"*64, "3"*64
        self.pins = canonical(dict(runtime=self.binary))
        signed = canonical(dict(record=dict(config=dict(flavor="runtime"), config_sha256="4"*64)))
        stdout = canonical(dict(record=dict(flavor="runtime"), sha256="4"*64))
        version = ("client git sha: " + self.policy["head"] +
                   " go: go1.27.5 build flags: -trimpath flavor=runtime").encode()
        files = {"diagnostic.stdout": stdout, "diagnostic.stderr": b"",
                 "diagnostic-help.txt": b"--effective-config"}
        proof = canonical(dict(schemaVersion=1, flavor="runtime", status="passed", supported=True,
            exitCode=0, binarySHA256=self.binary, signedConfigSHA256=sha(signed),
            stdoutSHA256=sha(stdout), stderrSHA256=sha(b""),
            helpSHA256=sha(files["diagnostic-help.txt"])))
        files["effective-config-proof.json"] = proof
        (self.bundle/"signed-config.json").write_bytes(signed)
        for name, raw in files.items():
            (self.bundle/name).write_bytes(raw)
            (self.native/name).write_bytes(raw)
        (self.native/"version.stdout").write_bytes(version)
        (self.native/"version.stderr").write_bytes(b"")
        self.att = dict(schemaVersion=1, kind="local-native-execution", flavor="runtime",
            platform="linux/amd64", machine="x86_64", kernel="fixture", head=self.policy["head"],
            inputPin=self.pin, transferPin=self.transfer, binarySHA256=self.binary, versionExit=0,
            versionSHA256=sha(version), versionStderrSHA256=sha(b""),
            effectiveConfigSHA256=sha(proof), cloudflared=None)
        self.save()

    def save(self):
        (self.native/"native-attestation.json").write_bytes(attestation_bytes(self.att))

    def check(self):
        return native_evidence(self.root, "runtime", self.pins, self.pin, self.bundle,
                               self.transfer, self.build, self.policy)

    def test_cross_and_native_origin_remain_distinct(self):
        self.assertEqual(self.check(), "cross")
        self.build["toolchain"]["host"] = "linux/amd64"
        self.assertEqual(self.check(), "native")
        del self.build["toolchain"]["host"]
        self.assertEqual(recorded_mode(self.build), "cross")

    def test_invalid_host(self):
        for host in ("windows/amd64", "linux/mips", "", None):
            with self.subTest(host=host), self.assertRaises(ValueError):
                self.build["toolchain"]["host"] = host
                self.check()

    def test_attestation_substitution(self):
        for key, value in (("machine", "aarch64"), ("head", "b"*40), ("inputPin", "0"*64),
                           ("transferPin", "0"*64), ("binarySHA256", "0"*64),
                           ("versionExit", False), ("cloudflared", {}), ("schemaVersion", True)):
            with self.subTest(key=key):
                old = self.att[key]
                self.att[key] = value
                self.save()
                with self.assertRaises(ValueError):
                    self.check()
                self.att[key] = old
        self.save()

    def test_output_and_diagnostic_substitution(self):
        for name in ("version.stdout", "version.stderr", "diagnostic.stdout",
                     "diagnostic-help.txt", "effective-config-proof.json"):
            with self.subTest(name=name):
                p = self.native/name
                old = p.read_bytes()
                p.write_bytes(old+b"x")
                with self.assertRaises(ValueError):
                    self.check()
                p.write_bytes(old)

    def test_missing_independent_transfer_pin(self):
        self.transfer = ""
        with self.assertRaises(ValueError):
            self.check()


class BuildHostCompatibilityTests(unittest.TestCase):
    def test_legacy_explicit_and_invalid_hosts(self):
        from integrated_artifact_provenance import check_source_build
        locks = {"go.mod": "1"*64, "go.sum": "2"*64}
        source = canonical(dict(schemaVersion=1, scope="git-visible-working-tree",
            head="a"*40, dirty=False, release=True, excludedUntracked=[],
            files=[dict(path=n, sha256=h, executable=False, tracked=True)
                   for n,h in locks.items()]))
        build = dict(schemaVersion=1, sourceSHA256=sha(source), flavor="runtime",
            target="./cmd/client-runtime", toolchain=dict(version="go1.27.5", launcherSHA256="3"*64),
            effective=dict(GOOS="linux", GOARCH="amd64", GOAMD64="v1", CGO_ENABLED="0",
                GOFLAGS="", GOWORK="off", GOTOOLCHAIN="local", GOENV="", GOEXPERIMENT="",
                GOVERSION="go1.27.5"), flags=["-trimpath"], locks=locks, environmentPolicy="offline-go-v1")
        check_source_build(source, canonical(build))
        for host in ("linux/arm64", "linux/amd64"):
            build["toolchain"]["host"] = host
            check_source_build(source, canonical(build))
        for host in ("windows/amd64", "linux/386", None):
            build["toolchain"]["host"] = host
            with self.subTest(host=host), self.assertRaises(ValueError):
                check_source_build(source, canonical(build))
        build["toolchain"]["host"] = "linux/arm64"
        build["toolchain"]["unexpected"] = "value"
        with self.assertRaises(ValueError):
            check_source_build(source, canonical(build))


class NativeCollectorTests(unittest.TestCase):
    def test_collection_and_host_guard_without_running_binaries(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import native_release_collector as collector
        from release_platform import Target
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_root = root/"builds/runtime"
            build_root.mkdir(parents=True)
            (build_root/"runtime").write_bytes(b"fixture binary")
            pins = canonical({"runtime": sha(b"fixture binary"), "build.json": "a"*64})
            (root/"runtime.pins.json").write_bytes(pins)
            signed = canonical(dict(record=dict(flavor="runtime", artifact_sha256=sha(b"fixture binary"),
                build_sha256="a"*64, config={"flavor":"runtime"}, config_sha256="b"*64)))
            (root/"artifacts/runtime").mkdir(parents=True)
            (root/"artifacts/runtime/signed-config.json").write_bytes(signed)
            manifest = (sha(pins)+"  runtime.pins.json\n" +
                sha(b"fixture binary")+"  builds/runtime/runtime\n" +
                sha(signed)+"  artifacts/runtime/signed-config.json\n").encode()
            (root/"TRANSFER-SHA256SUMS").write_bytes(manifest)
            policy = dict(platform="linux/amd64", head="a"*40)
            with patch.object(collector, "admit", return_value=({}, {}, {}, policy)), \
                 patch.object(collector, "disk_host", return_value=Target("linux/arm64")), \
                 patch.object(collector, "run_sealed") as run:
                with self.assertRaises(ValueError):
                    collector.collect(root, "runtime", pins, sha(pins), sha(manifest), root/"out")
                run.assert_not_called()
            outputs = [SimpleNamespace(returncode=0, stdout=v, stderr=b"") for v in
                       (b"version", b"--effective-config", canonical(dict(record={"flavor":"runtime"}, sha256="b"*64)))]
            with patch.object(collector, "admit", return_value=({}, {}, {}, policy)), \
                 patch.object(collector, "disk_host", return_value=Target("linux/amd64")), \
                 patch.object(collector.platform, "machine", return_value="x86_64"), \
                 patch.object(collector, "verify_version_output"), \
                 patch.object(collector, "run_sealed", side_effect=outputs) as run:
                native = collector.collect(root, "runtime", pins, sha(pins), sha(manifest), root/"out")
                self.assertEqual(run.call_count, 3)
                self.assertTrue((native/"native-attestation.json").is_file())


if __name__ == "__main__":
    unittest.main()
