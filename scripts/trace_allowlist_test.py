import unittest
from trace_allowlist import audit
ROOT='1 execve("/usr/bin/bwrap", [], []) = 0\n'
SEALED=ROOT+'1 execve("/closure/go/bin/go", [], []) = 0\n'
class Tests(unittest.TestCase):
 def test_paths(self):
  for path,ok in [("/closure/go/go.env",True),("/etc/passwd",False),("/closure/../etc/passwd",False),("relative",False)]:
   self.assertEqual(not audit(SEALED+f'1 openat(AT_FDCWD, "{path}", O_RDONLY) = 3')["violations"],ok)
 def test_missing(self):self.assertTrue(audit("")["violations"])
 def test_write(self):self.assertTrue(audit(SEALED+'1 openat(AT_FDCWD, "/closure/x", O_RDWR) = 3')["violations"])
 def test_unknown(self):self.assertTrue(audit(SEALED+'2 openat(AT_FDCWD, "/proc/stat", O_RDONLY) = 4')["violations"])
 def test_interleaved(self):
  raw=SEALED+'1 clone(flags=CLONE_THREAD <unfinished ...>\n2 openat(AT_FDCWD, "/proc/stat", O_RDONLY) = 4\n1 <... clone resumed>)            = 3 /* 2 in strace\'s PID NS */'
  self.assertFalse(audit(raw)["violations"])
 def test_births(self):
  for call in ("clone","clone3","fork","vfork"):
   self.assertFalse(audit(SEALED+f'1 {call}() = 2\n2 openat(AT_FDCWD, "/proc/stat", O_RDONLY) = 4')["violations"])
 def test_unmatched(self):self.assertTrue(audit(SEALED+'2 <... openat resumed> ) = 3')["violations"])
 def test_retired(self):self.assertTrue(audit(SEALED+'1 fork() = 2\n2 +++ exited with 0 +++\n2 openat(AT_FDCWD, "/proc/stat", O_RDONLY) = 4')["violations"])
 def test_execveat(self):self.assertTrue(audit(SEALED+'1 execveat(3, "", [], [], AT_EMPTY_PATH) = 0')["violations"])
 def test_missing_translation(self):
  raw=ROOT+'1 clone(flags=CLONE_NEWPID) = 2\n2 fork() = 3\n3 execve("/closure/go/bin/go", [], []) = 0'
  self.assertTrue(any("missing namespace translation" in v for v in audit(raw)["violations"]))
 def test_reuse(self):
  raw=SEALED+'1 fork() = 2\n2 +++ exited with 0 +++\n1 fork() = 2'
  self.assertTrue(any("invalid child identity" in v for v in audit(raw)["violations"]))
 def test_interleaved_multiple(self):
  raw=SEALED+'1 fork() = 2\n1 openat(AT_FDCWD, "/proc/stat", <unfinished ...>\n2 openat(AT_FDCWD, "/proc/self/maps", <unfinished ...>\n2 <... openat resumed> O_RDONLY) = 4\n1 <... openat resumed> O_RDONLY) = 3'
  self.assertEqual(audit(raw)["successfulOpens"],2)
  self.assertFalse(audit(raw)["violations"])
if __name__=="__main__":unittest.main()
