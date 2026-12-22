"""Scoped owner/borrower lifecycle. Generation IDs supplied by trusted manager."""
import threading,uuid
from contextlib import contextmanager
from toolchain_storage import StoreFuse,CloseNotAttempted
from fuse_supervisor import mounted,CleanupPending

class Owner:
    def __init__(self,store,generation):
        self._store=store;self.generation=generation
        self._lock=threading.Lock();self._state="ACTIVE";self._borrowers=0;self._pending=[]
        if hasattr(store,"_claim"):store._claim()
        self._account_id=uuid.uuid4().hex
        self._account("ACTIVE")
    def _account(self,state):
        if hasattr(self._store,"_account"):self._store._account(self._account_id,state)
    @property
    def state(self):
        with self._lock:return self._state
    def borrow(self,generation):
        with self._lock:
            if self._state!="ACTIVE" or generation!=self.generation:raise ValueError("generation or admission")
            self._borrowers+=1
            return Borrower(self)
    def _finish(self):
        if self._state=="CLOSING" and not self._borrowers:
            try:getattr(self._store,"_close_owned",self._store.close)()
            except CloseNotAttempted:
                self._state="QUARANTINED"
                return
            except OSError:
                if getattr(self._store,"_fd",None) is not None:raise
                self._state="CLOSED"
                raise
            self._state="CLOSED"
    def close(self):
        with self._lock:
            if self._state=="ACTIVE":self._account("RETIRED");self._state="CLOSING"
            self._finish()

    def quarantine(self,lease,pending):
        with self._lock:
            self._account("QUARANTINED");self._state="QUARANTINED";self._pending.append((lease,pending))
    def retain_pending(self,generation,pending):
        """Atomically retain storage while an admitted invocation is unresolved."""
        with self._lock:
            if generation!=self.generation or not self._borrowers or self._state=="CLOSED":
                raise ValueError("pending invocation ownership")
            self._borrowers+=1
            self._account("QUARANTINED");self._state="QUARANTINED"
            self._pending.append((Borrower(self),pending))

    def reap(self):
        with self._lock:
            done=[]
            for pair in self._pending:
                if pair[1].reap():done.append(pair)
            for pair in done:self._pending.remove(pair)
            if not self._pending and self._state=="QUARANTINED":self._account("RETIRED");self._state="CLOSING"
        for lease,_ in done:lease.close()
        with self._lock:self._finish()

class Manager:
    def __init__(self,budget=None):self._lock=threading.Lock();self._current=None;self._retired=[];self._budgets=set() if budget is None else {budget}
    def replace(self,store):
        with self._lock:
            owner=Owner(store,object())
            if hasattr(store,"_lease"):self._budgets.add(store._lease._budget)
            if self._current:
                self._retired.append(self._current)
                previous=self._current;self._current=owner
                previous.close()
            self._current=owner
            return owner
    def reap(self):
        with self._lock:
            for budget in self._budgets:budget.reap_cleanup()
            for owner in self._retired:owner.reap()
            self._retired=[o for o in self._retired if o.state!="CLOSED"]
            if self._current:self._current.reap()
    def borrow(self,generation):
        with self._lock:
            if self._current is None:raise ValueError("no generation")
            return self._current.borrow(generation)

class Borrower:
    def __init__(self,owner):self._owner=owner;self._closed=False
    def close(self):
        o=self._owner
        with o._lock:
            if not self._closed:
                self._closed=True;o._borrowers-=1;o._finish()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()

@contextmanager
def mount_owner(owner,generation,target):
    lease=owner.borrow(generation)
    try:
        with mounted(StoreFuse(owner._store),target) as pid:yield pid
    except CleanupPending as pending:
        owner.quarantine(lease,pending);lease=None;raise
    finally:
        if lease is not None:lease.close()
