"""Local build input admission; trusted caller supplies independent manifest pin."""
import hashlib
import json
import threading
from contextlib import contextmanager
from pathlib import Path
from source_provenance import canonical, unique_object
from storage_lifecycle import Manager, mount_owner
from toolchain_storage import SealedStore

VIEWS = frozenset(("src", "go", "modules"))

class BuildInputs:
    def __init__(self, pin, budget, limits, *, origin_pins):
        if not isinstance(pin,str) or len(pin)!=64 or any(c not in "0123456789abcdef" for c in pin):
            raise ValueError("manifest pin")
        if set(limits)!=VIEWS:
            raise ValueError("build limits")
        if set(origin_pins)!=VIEWS:raise ValueError("origin pin set")
        self._origin_pins=dict(origin_pins)
        self._lock=threading.RLock()
        self._closing=False
        self._pin=pin
        self._budget=budget
        self._limits=dict(limits)
        self._manager=Manager(budget)

    def install(self, roots, raw, *, origins):
        with self._lock:
            if self._closing:raise ValueError("build inputs closing")
            return self._install(roots,raw,origins)

    def _install(self, roots, raw, origins):
        if hashlib.sha256(raw).hexdigest()!=self._pin:
            raise ValueError("manifest pin mismatch")
        m=json.loads(raw,object_pairs_hook=unique_object)
        if canonical(m)!=raw or set(m)!={"files","directories","origins"}:
            raise ValueError("manifest schema")
        if any(set(m[k])!=VIEWS for k in m) or set(roots)!=VIEWS:
            raise ValueError("build view set")
        if any(not isinstance(m["origins"][k],str) or len(m["origins"][k])!=64 or any(c not in "0123456789abcdef" for c in m["origins"][k]) for k in VIEWS):
            raise ValueError("origin identity")
        if set(origins)!=VIEWS or m["origins"]!=self._origin_pins:raise ValueError("origin authority mismatch")
        if any(hashlib.sha256(origins[k]).hexdigest()!=self._origin_pins[k] for k in VIEWS):raise ValueError("origin receipt mismatch")
        for k in VIEWS:
            receipt=json.loads(origins[k],object_pairs_hook=unique_object)
            if canonical(receipt)!=origins[k] or receipt!={"view":k,"files":m["files"][k],"directories":m["directories"][k]}:
                raise ValueError("origin receipt inventory mismatch")
        if not m["files"]["go"].get("bin/go",{}).get("executable") or "go.mod" not in m["files"]["src"]:
            raise ValueError("required build inputs")
        paths={k:Path(v) for k,v in roots.items()}
        if any(p.resolve(strict=True)!=p or not p.is_dir() for p in paths.values()):
            raise ValueError("input root")
        if any(a.is_relative_to(b) for k,a in paths.items() for j,b in paths.items() if k!=j):
            raise ValueError("overlapping inputs")
        store=SealedStore(m["files"],paths,self._limits,self._budget,
                          origins,
                          m["directories"])
        try:
            return self._manager.replace(store).generation
        except BaseException:
            if not store._claimed:store.close()
            raise

    @contextmanager
    def mounted(self,generation,target):
        with self._lock:
            if self._closing:raise ValueError("build inputs closing")
            lease=self._manager.borrow(generation)
        with lease:
            owner=lease._owner
            with mount_owner(owner,generation,target) as pid:
                yield tuple(Path(target)/k for k in ("src","go","modules")),pid

    def close(self):
        with self._lock:
            self._closing=True
            with self._manager._lock:
                if self._manager._current:self._manager._current.close()
    def reap(self):
        with self._lock:self._manager.reap()
