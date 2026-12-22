import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import build_provenance as bp
from source_provenance import canonical, capture, git


class BuildProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        git(self.root, "init", "-q")
        (self.root / "go.mod").write_text("module github.com/openai/tunnel-client\n\ngo 1.27\n")
        (self.root / "go.sum").touch()
        git(self.root, "add", ".")
        git(self.root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "base")
        self.env = bp.build_environment("linux", "arm64", "/cache", "/modules")
        self.effective = {k: self.env[k] for k in ("GOOS", "GOARCH", "CGO_ENABLED", "GOFLAGS", "GOWORK", "GOTOOLCHAIN", "GOENV", "GOEXPERIMENT")}
        self.effective.update(GOENV="", GOVERSION="go1.27.5", GOARM64="v8.0")
        self.raw = canonical(capture(self.root))
        self.go = self.root / "go.mod"

    def record(self):
        with patch.object(bp, "run_go", return_value=json.dumps(self.effective)):
            return bp.identity(self.root, self.raw, self.go, self.env, "runtime")

    def test_identity(self):
        record = self.record()
        self.assertEqual(record["sourceSHA256"], bp.digest(self.raw))
        self.assertEqual(record["flags"], list(bp.FLAGS))
        self.assertEqual(record["locks"]["go.mod"], bp.digest(self.go.read_bytes()))
        bp.verify_record(canonical(record), self.record())
        for key, value in [("sourceSHA256", "0"*64), ("flags", []), ("flavor", "full")]:
            changed = copy.deepcopy(record)
            changed[key] = value
            with self.assertRaises(ValueError):
                bp.verify_record(canonical(changed), record)

    def test_environment(self):
        self.env["SECRET_TOKEN"] = "not-recorded"
        with self.assertRaisesRegex(ValueError, "environment"):
            self.record()
        del self.env["SECRET_TOKEN"]
        self.effective["CGO_ENABLED"] = "1"
        with self.assertRaisesRegex(ValueError, "effective environment"):
            self.record()
        with self.assertRaises(ValueError):
            bp.build_environment("plan9", "arm64", "/cache", "/modules")

    def test_source_mutation(self):
        self.go.write_text("changed")
        with self.assertRaises(ValueError):
            self.record()

    def test_metadata(self):
        record = self.record()
        output = "binary: go1.27.5\n\tpath\tgithub.com/openai/tunnel-client/cmd/client-runtime\n"
        settings = {"GOOS":"linux", "GOARCH":"arm64", "CGO_ENABLED":"0", "-trimpath":"true",
                    "-buildmode":"exe", "-compiler":"gc", "GOARM64":"v8.0"}
        output += "".join(f"\tbuild\t{k}={v}\n" for k,v in settings.items())
        self.assertEqual(settings, bp.verify_binary_metadata(record, output))
        for old,new in [("go1.27.5","go1.26.4"), ("GOOS=linux","GOOS=windows"),
                        ("CGO_ENABLED=0","CGO_ENABLED=1"), ("-trimpath=true","-trimpath=false"),
                        ("cmd/client-runtime","cmd/client"), ("GOARM64=v8.0","GOARM64=v9.0")]:
            with self.assertRaises(ValueError):
                bp.verify_binary_metadata(record, output.replace(old,new))
        with self.assertRaises(ValueError):
            bp.verify_binary_metadata(record, output+"\tbuild\tvcs.modified=true\n")

    def test_linked_metadata(self):
        record = self.record()
        head = "a"*40
        flags = bp.linker_flags(record, head)
        self.assertIn("Flavor=runtime", flags)
        with self.assertRaises(ValueError):
            bp.linker_flags(record, "bad")
        output = "1.0.0 git sha: "+head+" go: go1.27.5 build flags: "+" ".join(bp.FLAGS)+" flavor=runtime"
        bp.verify_version_output(record, head, output)
        for old,new in [(head,"b"*40), ("flavor=runtime","flavor=full"),
                        ("go1.27.5","go1.26.4"), ("-trimpath","-race")]:
            with self.assertRaises(ValueError):
                bp.verify_version_output(record, head, output.replace(old,new))

    def test_duplicate_binary_path(self):
        record = self.record()
        with self.assertRaisesRegex(ValueError, "duplicate binary path"):
            bp.verify_binary_metadata(record, "binary: go1.27.5\n\tpath\ta\n\tpath\tb\n")


if __name__ == "__main__":
    unittest.main()
