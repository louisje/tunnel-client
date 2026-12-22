"""Local-only activation rehearsal with independently supplied binary pins."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def activate(root, target, pin, fault=None):
    if target not in ("previous", "current"):
        raise ValueError("invalid target")
    binary = root / target
    if digest(binary) != pin:
        raise ValueError("binary pin mismatch")
    subprocess.run([str(binary), "--version"], check=True, capture_output=True)
    temporary = root / "active.next"
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(target)
    if fault == "before":
        os._exit(71)
    os.replace(temporary, root / "active")
    fd = os.open(root, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    if fault == "after":
        os._exit(72)

class Rehearsal(unittest.TestCase):
    def test_activation_and_crash(self):
        import shutil
        previous = Path(os.environ["L7_PREVIOUS"])
        current = Path(os.environ["L7_CURRENT"])
        pins = {"previous": os.environ["L7_PREVIOUS_PIN"], "current": os.environ["L7_CURRENT_PIN"]}
        self.assertNotEqual(*pins.values())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, source in (("previous", previous), ("current", current)):
                shutil.copy2(source, root / name)
                self.assertEqual(digest(root / name), pins[name])
            for fault, expected, status in (("before", "current", 71), ("after", "previous", 72)):
                activate(root, "current", pins["current"])
                pid = os.fork()
                if pid == 0:
                    activate(root, "previous", pins["previous"], fault)
                    os._exit(99)
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), status)
                self.assertEqual(os.readlink(root / "active"), expected)
                activate(root, "previous", pins["previous"])
                self.assertEqual(digest(root / "active"), pins["previous"])
            activate(root, "current", pins["current"])
            with self.assertRaisesRegex(ValueError, "pin mismatch"):
                activate(root, "previous", pins["current"])
            self.assertEqual(os.readlink(root / "active"), "current")
