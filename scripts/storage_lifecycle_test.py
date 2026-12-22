import unittest,threading,concurrent.futures
from storage_lifecycle import Owner,Manager
from toolchain_storage import Budget
class Store:
 def __init__(self,b):self.lease=b.reserve(10);self.calls=0
 def close(self):self.calls+=1;self.lease.close()
 def _account(self,generation,state):self.lease.classify(generation,state)
class Tests(unittest.TestCase):
 def test_active(self):
  b=Budget(20);s=Store(b);o=Owner(s,1);l=o.borrow(1);o.close()
  self.assertEqual(o.state,"CLOSING");self.assertEqual(b.used,10)
  with self.assertRaises(ValueError):o.borrow(1)
  l.close();self.assertEqual(o.state,"CLOSED");self.assertEqual(b.used,0)
 def test_retired(self):
  b=Budget(20);a=Owner(Store(b),1);l=a.borrow(1);a.close();c=Owner(Store(b),2)
  self.assertEqual(b.used,20)
  with self.assertRaises(ValueError):c.borrow(1)
  with self.assertRaises(ValueError):b.reserve(1)
  l.close();self.assertEqual(b.used,10);c.close();self.assertEqual(b.used,0)
 def test_concurrent(self):
  b=Budget(10);s=Store(b);o=Owner(s,1);l=o.borrow(1);bar=threading.Barrier(8)
  def close(i):
   bar.wait()
   if i%2:l.close()
   else:o.close()
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as p:list(p.map(close,range(8)))
  self.assertEqual(s.calls,1);self.assertEqual(b.used,0);self.assertEqual(o.state,"CLOSED")
 def test_multiple_pending_generation(self):
  class Pending:
   ready=False
   def reap(self):return self.ready
  b=Budget(20);m=Manager();s=Store(b);a=m.replace(s)
  p,q=Pending(),Pending()
  with a.borrow(a.generation):
   a.retain_pending(a.generation,p)
   a.retain_pending(a.generation,q)
  c=m.replace(Store(b))
  self.assertEqual(b.used,20)
  with self.assertRaises(ValueError):m.borrow(a.generation)
  p.ready=True;m.reap()
  self.assertEqual(a.state,"QUARANTINED");self.assertEqual(b.used,20)
  q.ready=True;m.reap();m.reap()
  self.assertEqual(a.state,"CLOSED");self.assertEqual(s.calls,1);self.assertEqual(b.used,10)
  c.close();self.assertEqual(b.used,0)
 def test_accounting_quarantine(self):
  class Pending:
   ready=False
   def reap(self):return self.ready
  b=Budget(20);m=Manager();a=m.replace(Store(b));p=Pending()
  with a.borrow(a.generation):a.retain_pending(a.generation,p)
  c=m.replace(Store(b))
  snap=b.snapshot()
  self.assertEqual(snap["states"],dict(RESERVED=0,ACTIVE=10,RETIRED=0,QUARANTINED=10))
  self.assertEqual(len({e["generation"] for e in snap["entries"]}),2)
  with self.assertRaises(ValueError):b.reserve(1)
  p.ready=True;m.reap()
  self.assertEqual(b.snapshot()["used"],10)
  c.close();self.assertEqual(b.snapshot()["entries"],[])
 def test_reservation_contention(self):
  b=Budget(10);bar=threading.Barrier(8)
  def reserve(i):
   bar.wait()
   try:return b.reserve(10)
   except ValueError:return None
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as p:leases=[x for x in p.map(reserve,range(8)) if x]
  self.assertEqual(len(leases),1);self.assertEqual(b.snapshot()["states"]["RESERVED"],10)
  old=leases[0];new=old.transfer();old.close()
  self.assertEqual(b.snapshot()["used"],10)
  new.close();new.close();self.assertEqual(b.snapshot()["used"],0)
 def test_concurrent_snapshot(self):
  b=Budget(80);bar=threading.Barrier(8)
  def cycle(i):
   bar.wait()
   for _ in range(40):
    l=b.reserve(10)
    snap=b.snapshot()
    self.assertEqual(snap["used"],sum(e["size"] for e in snap["entries"]))
    self.assertEqual(snap["used"],sum(snap["states"].values()))
    self.assertEqual(snap["used"]+snap["available"],80)
    l.close()
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as p:list(p.map(cycle,range(8)))
  self.assertEqual(b.snapshot()["used"],0)
if __name__=="__main__":unittest.main()
