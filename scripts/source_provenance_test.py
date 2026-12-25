import tempfile
import subprocess
import sys
import json
import os
from unittest.mock import patch
import source_provenance
import unittest
from pathlib import Path
from source_provenance import capture, git


class SourceProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        git(self.root, "init", "-q")
        # Keep synthetic fixture bytes stable across Windows Git autocrlf setups.
        git(self.root, "config", "core.autocrlf", "false")
        (self.root / "source").write_text("original")
        (self.root / ".gitignore").write_text("ignored\n")
        git(self.root, "add", ".")
        git(self.root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "base")

    def test_clean_reproducible(self):
        a = capture(self.root, release=True)
        self.assertEqual(a, capture(self.root, release=True))
        self.assertFalse(a["dirty"])
        (self.root / "ignored").write_text("not in scope")
        self.assertEqual(a, capture(self.root, release=True))

    def test_dirty_and_staged(self):
        a = capture(self.root)
        (self.root / "source").write_text("changed")
        b = capture(self.root)
        self.assertTrue(b["dirty"])
        self.assertNotEqual(a, b)
        git(self.root, "add", "source")
        self.assertEqual(b, capture(self.root))
        with self.assertRaises(ValueError):
            capture(self.root, release=True)

    def test_untracked_disposition(self):
        a = capture(self.root)
        (self.root / "extra").write_text("extra")
        b = capture(self.root)
        self.assertNotEqual(a, b)
        self.assertIn("extra", [f["path"] for f in b["files"]])
        c = capture(self.root, ["extra"])
        self.assertTrue(c["dirty"])
        self.assertEqual(c["excludedUntracked"], ["extra"])
        self.assertNotIn("extra", [f["path"] for f in c["files"]])
        for name in ["source", "missing"]:
            with self.assertRaises(ValueError):
                capture(self.root, [name])

    def test_missing_and_symlink(self):
        (self.root / "source").unlink()
        with self.assertRaises(ValueError):
            capture(self.root)
        (self.root / "source").symlink_to(".gitignore")
        with self.assertRaises(ValueError):
            capture(self.root)

    def test_mode_and_newline_path(self):
        p = self.root / "source"
        a = capture(self.root)
        p.chmod(0o755)
        after_chmod = capture(self.root)
        if source_provenance.file_mode_representable():
            self.assertNotEqual(a, after_chmod)
        else:
            self.assertEqual(a, after_chmod)
        # Win32 file names cannot contain line breaks; keep this byte-safe
        # Git path case on POSIX, where it is a valid filename.
        if os.name != "nt":
            (self.root / "line\nbreak").write_text("x")
            self.assertIn("line\nbreak", [f["path"] for f in capture(self.root)["files"]])

    def test_index_flags(self):
        for flag, undo in [("--assume-unchanged", "--no-assume-unchanged"),
                           ("--skip-worktree", "--no-skip-worktree")]:
            git(self.root, "update-index", flag, "source")
            with self.assertRaisesRegex(ValueError, "index flags"):
                capture(self.root)
            git(self.root, "update-index", undo, "source")

    def test_unmerged(self):
        blob = git(self.root, "rev-parse", "HEAD:source").decode().strip()
        subprocess.run(["git", "-C", str(self.root), "update-index", "--index-info"],
                       input=f"0 {'0'*40}\tsource\n100644 {blob} 1\tsource\n100644 {blob} 2\tsource\n".encode(), check=True)
        with self.assertRaisesRegex(ValueError, "unmerged"):
            capture(self.root)

    def test_capture_race(self):
        original = source_provenance.snapshot
        calls = 0
        def mutate(*args):
            nonlocal calls
            result = original(*args)
            calls += 1
            if calls == 1:
                (self.root / "source").write_text("changed between passes")
            return result
        with patch.object(source_provenance, "snapshot", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "between inventory"):
                capture(self.root)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.json"
            script = Path(source_provenance.__file__).resolve()
            def run(action, *extra):
                return subprocess.run([sys.executable, str(script), action,
                    "--root", str(self.root), "--manifest", str(manifest), *extra],
                    capture_output=True).returncode
            self.assertEqual(0, run("capture"))
            self.assertEqual(0, run("verify"))
            self.assertNotEqual(0, run("capture"))
            original = manifest.read_text()
            data = json.loads(original)
            data["files"][0]["sha256"] = "0"*64
            manifest.write_text(json.dumps(data))
            self.assertNotEqual(0, run("verify"))
            manifest.write_text(original)
            (self.root / "unexpected").write_text("x")
            self.assertNotEqual(0, run("verify"))
            (self.root / "unexpected").unlink()
            git(self.root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--allow-empty", "-qm", "new head")
            self.assertNotEqual(0, run("verify"))

    def test_raw_identity_even_if_status_clean(self):
        original = source_provenance.git
        def hide_status(root, *args):
            if "status" in args:
                return b""
            return original(root, *args)
        with patch.object(source_provenance, "git", side_effect=hide_status):
            (self.root / "source").write_text("changed")
            with self.assertRaisesRegex(ValueError, "raw source"):
                capture(self.root, release=True)
            git(self.root, "add", "source")
            with self.assertRaisesRegex(ValueError, "clean working tree"):
                capture(self.root, release=True)

    def test_canonical_rejections(self):
        actual = capture(self.root)
        canonical = source_provenance.canonical
        verify = source_provenance.verify_manifest
        verify(canonical(actual), actual)
        variants = [canonical(actual).replace(b'"schemaVersion": 1', b'"schemaVersion": true'),
                    canonical(actual).replace(b'"schemaVersion": 1', b'"schemaVersion": 1, "schemaVersion": 1'),
                    json.dumps(actual).encode()]
        for mutate in [lambda x: x["files"].append(x["files"][0]),
                       lambda x: x["files"][0].update(path="../source"),
                       lambda x: x.update(extra=True),
                       lambda x: x["files"][0].update(tracked=1)]:
            value = json.loads(canonical(actual))
            mutate(value)
            variants.append(canonical(value))
        for raw in variants:
            with self.assertRaises(ValueError):
                verify(raw, actual)

    def test_windows_mode_authority_preserves_content_and_index_gates(self):
        source = self.root / "source"
        source.chmod(0o755)
        with patch.object(source_provenance, "file_mode_representable", return_value=False):
            clean = capture(self.root, release=True)
            self.assertFalse(clean["dirty"])
            source_record = next(f for f in clean["files"] if f["path"] == "source")
            self.assertFalse(source_record["executable"])

            source.write_text("changed")
            self.assertTrue(capture(self.root)["dirty"])
            with self.assertRaises(ValueError):
                capture(self.root, release=True)

            source.write_text("original")
            git(self.root, "update-index", "--chmod=+x", "source")
            with self.assertRaisesRegex(ValueError, "clean working tree"):
                capture(self.root, release=True)
            git(self.root, "update-index", "--chmod=-x", "source")
            self.assertFalse(capture(self.root, release=True)["dirty"])

    def test_release_mode_mismatch(self):
        if source_provenance.file_mode_representable():
            (self.root / "source").chmod(0o755)
        else:
            git(self.root, "update-index", "--chmod=+x", "source")
        with self.assertRaises(ValueError):
            capture(self.root, release=True)


if __name__ == "__main__":
    unittest.main()
