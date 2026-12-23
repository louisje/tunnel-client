import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("preview_verify", Path(__file__).with_name("verify-local-preview.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class PreviewVerifyTests(unittest.TestCase):
    def test_binding_and_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "go.mod").write_text("module test")
            (d / "go.sum").write_text("locked")
            (d / "scripts").mkdir()
            (d / "scripts/preview-version").write_text("0.0.24-preview.1")
            out = d / "output"
            out.mkdir()
            binary = out / "tunnel-client-linux-arm64"
            binary.write_bytes(b"fixture binary")
            source, tree, version = "a" * 40, "b" * 40, "0.0.24-preview.1"
            record = {"source_commit": source, "source_tree": tree, "version": version,
                      "source_state": "uncommitted-fixture", "go_version": "go version fixture",
                      "binary_sha256": module.sha(binary), "go_mod_sha256": module.sha(d / "go.mod"),
                      "go_sum_sha256": module.sha(d / "go.sum")}
            provenance = out / "preview-provenance.json"
            provenance.write_text(json.dumps(record))
            (out / "SHA256SUMS").write_text(f"{module.sha(binary)}  {binary.name}\n{module.sha(provenance)}  {provenance.name}\n")
            module.verify(out, source, tree, version, d, fixture=True)
            with self.assertRaises(ValueError):
                module.verify(out, source, tree, version, d)
            with self.assertRaises(ValueError):
                module.verify(out, "c" * 40, tree, version, d, fixture=True)
            extra = out / "unexpected"
            extra.write_text("extra")
            with self.assertRaises(ValueError):
                module.verify(out, source, tree, version, d, fixture=True)
            extra.unlink()
            binary.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                module.verify(out, source, tree, version, d, fixture=True)

if __name__ == "__main__":
    unittest.main()
