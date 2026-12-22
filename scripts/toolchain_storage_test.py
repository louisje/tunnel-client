import unittest,concurrent.futures
from toolchain_storage import plan,Budget
def entry(n=4,exe=False):return {"sha256":"a"*64,"size":n,"executable":exe}
class Tests(unittest.TestCase):
 def test_dedup(self):
  v=plan({"go":{"a":entry()},"ui":{"b":entry(exe=True)}},{"go":4,"ui":4},4096)
  self.assertEqual(v["uniqueBytes"],4);self.assertTrue(v["views"]["ui"]["files"]["b"]["executable"])
 def test_limits(self):
  for limits,g in (({"go":3},4096),({"go":4},4)):
   with self.assertRaises(ValueError):plan({"go":{"a":entry()}},limits,g)
 def test_paths(self):
  for p in ("../a","/a","a//b",".git/a","a/./b"):
   with self.assertRaises(ValueError):plan({"go":{p:entry()}},{"go":4},4096)
 def test_conflict(self):
  for files in ({"a":entry(),"b":entry(5)},{"a":entry(),"a/b":entry()}):
   with self.assertRaises(ValueError):plan({"go":files},{"go":20},4096)
 def test_release(self):
  b=Budget(4)
  with self.assertRaises(RuntimeError):
   with b.reserve(4):raise RuntimeError()
  self.assertEqual(b.used,0);l=b.reserve(4);l.close();l.close();self.assertEqual(b.used,0)
 def test_concurrent(self):
  b=Budget(4)
  def attempt(i):
   try:return b.reserve(1)
   except ValueError:return None
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:leases=list(pool.map(attempt,range(20)))
  self.assertEqual(b.used,4)
  for l in leases:
   if l:l.close()
  self.assertEqual(b.used,0)
if __name__=="__main__":unittest.main()
