"""Exercise isolated staging against a synthetic artifact bound to a real commit."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def sha(data):
    return hashlib.sha256(data).hexdigest()


class StagePreviewTest(unittest.TestCase):
    def test_stage_and_reject_modified_artifact(self):
        source = git("rev-parse", "HEAD").decode().strip()
        tree = git("rev-parse", "HEAD^{tree}").decode().strip()
        version = git("show", source + ":scripts/preview-version").decode().strip()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "artifact"
            artifact.mkdir()
            binary = artifact / "tunnel-client-linux-arm64"
            binary.write_bytes(b"synthetic fixture; never executed")
            record = {
                "version": version, "source_commit": source, "source_tree": tree,
                "source_state": "clean-commit", "go_version": "fixture",
                "binary_sha256": sha(binary.read_bytes()),
                "go_mod_sha256": sha(git("show", source + ":go.mod")),
                "go_sum_sha256": sha(git("show", source + ":go.sum")),
            }
            provenance = artifact / "preview-provenance.json"
            provenance.write_text(json.dumps(record))
            (artifact / "SHA256SUMS").write_text(
                sha(binary.read_bytes()) + "  " + binary.name + "\n" +
                sha(provenance.read_bytes()) + "  " + provenance.name + "\n")
            def stage(target):
                return subprocess.run(["bash", str(ROOT / "scripts/stage-local-preview.sh"),
                                       str(artifact), source, str(target)],
                                      cwd=ROOT, capture_output=True, text=True)
            output = root / "staged"
            result = stage(output)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((output / binary.name).read_bytes(), binary.read_bytes())
            self.assertNotEqual(stage(output).returncode, 0)
            extra = artifact / "unexpected"
            extra.write_text("extra")
            self.assertNotEqual(stage(root / "extra-rejected").returncode, 0)
            extra.unlink()
            binary.write_bytes(b"tampered")
            rejected = root / "rejected"
            self.assertNotEqual(stage(rejected).returncode, 0)
            self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
