import hashlib
import tempfile
import unittest
from pathlib import Path
from build_input_admission import BuildInputs
from dependency_cache_sealing import inventory
from source_provenance import canonical
from toolchain_storage import Budget

class AdmissionTest(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.roots={k:Path(self.t.name)/k for k in ("src","go","modules")}
        for p in self.roots.values():p.mkdir()
        (self.roots["src"]/"go.mod").write_text("module fixture")
        (self.roots["go"]/"bin").mkdir()
        go=self.roots["go"]/"bin/go";go.write_text("go");go.chmod(0o755)
        (self.roots["modules"]/"cache").write_text("cache")
        self.m={"files":{k:inventory(p) for k,p in self.roots.items()},"directories":{"src":[],"go":["bin"],"modules":[]},"origins":{k:"a"*64 for k in self.roots}}
        self.origins={k:canonical({"view":k,"files":self.m["files"][k],"directories":self.m["directories"][k]}) for k in self.roots}
        self.m["origins"]={k:hashlib.sha256(v).hexdigest() for k,v in self.origins.items()}
        self.b=Budget(1048576)
    def admission(self):
        raw=canonical(self.m)
        return BuildInputs(hashlib.sha256(raw).hexdigest(),self.b,{k:1024 for k in self.roots},origin_pins=self.m["origins"]),raw
    def test_generation(self):
        a,raw=self.admission();g=a.install(self.roots,raw,origins=self.origins)
        owner=a._manager._current
        with a._manager.borrow(g):
            new=a.install(self.roots,raw,origins=self.origins)
            self.assertNotEqual(g,new)
            self.assertEqual(owner.state,"CLOSING")
            self.assertEqual(owner._store.read("src","go.mod"),b"module fixture")
            with self.assertRaises(ValueError):a._manager.borrow(g)
        self.assertEqual(owner.state,"CLOSED")
        a._manager._current.close();self.assertEqual(self.b.used,0)
    def test_mutations(self):
        for k,p in (("src","go.mod"),("go","bin/go"),("modules","cache")):
            with self.subTest(k=k):
                a,raw=self.admission();f=self.roots[k]/p;old=f.read_bytes();f.write_bytes(b"changed")
                with self.assertRaises(ValueError):a.install(self.roots,raw,origins=self.origins)
                self.assertEqual(self.b.used,0);f.write_bytes(old)
    def test_pin(self):
        a,raw=self.admission()
        with self.assertRaises(ValueError):a.install(self.roots,raw+b" ",origins=self.origins)
    def test_topology(self):
        a,raw=self.admission();(self.roots["modules"]/"extra").mkdir()
        with self.assertRaises(ValueError):a.install(self.roots,raw,origins=self.origins)
    def test_missing_view(self):
        a,raw=self.admission()
        with self.assertRaises(ValueError):a.install({"src":self.roots["src"]},raw,origins=self.origins)

    def test_shutdown(self):
        a,raw=self.admission();g=a.install(self.roots,raw,origins=self.origins)
        with a._manager.borrow(g):
            a.close();self.assertGreater(self.b.used,0)
            with self.assertRaises(ValueError):a.install(self.roots,raw,origins=self.origins)
            with self.assertRaises(ValueError):
                with a.mounted(g,self.roots["src"]):pass
        a.reap();self.assertEqual(self.b.used,0)
    def test_origin(self):
        a,raw=self.admission()
        with self.assertRaises(ValueError):a.install(self.roots,raw,origins=dict(self.origins,go=b"wrong"))
        self.assertEqual(self.b.used,0)
    def test_capacity(self):
        a,raw=self.admission()
        a._limits["src"]=1
        with self.assertRaises(ValueError):a.install(self.roots,raw,origins=self.origins)
        self.assertEqual(self.b.used,0)
    def test_metadata(self):
        a,raw=self.admission();(self.roots["go"]/"bin/go").chmod(0o644)
        with self.assertRaises(ValueError):a.install(self.roots,raw,origins=self.origins)
        self.assertEqual(self.b.used,0)

    def test_receipt_semantics(self):
        self.origins["go"]=canonical({"view":"src","files":self.m["files"]["go"],"directories":["bin"]})
        self.m["origins"]["go"]=hashlib.sha256(self.origins["go"]).hexdigest()
        a,raw=self.admission()
        with self.assertRaisesRegex(ValueError,"inventory mismatch"):a.install(self.roots,raw,origins=self.origins)
        self.assertEqual(self.b.used,0)

    def test_shutdown_race(self):
        import threading
        from unittest.mock import patch
        a,raw=self.admission()
        entered=threading.Event();release=threading.Event();closing=threading.Event()
        errors=[];original=a._install
        def gated(*args):
            entered.set()
            if not release.wait(2):raise RuntimeError("barrier")
            return original(*args)
        def install():
            try:a.install(self.roots,raw,origins=self.origins)
            except BaseException as e:errors.append(e)
        def close():
            closing.set();a.close()
        with patch.object(a,"_install",gated):
            t=threading.Thread(target=install);t.start()
            try:
                self.assertTrue(entered.wait(2))
                c=threading.Thread(target=close);c.start()
                self.assertTrue(closing.wait(2))
            finally:release.set()
            t.join(2);c.join(2)
        self.assertFalse(t.is_alive() or c.is_alive());self.assertFalse(errors)
        self.assertEqual(self.b.used,0)
        with self.assertRaises(ValueError):a.install(self.roots,raw,origins=self.origins)

    def test_cleanup_pending(self):
        from unittest.mock import patch
        from contextlib import contextmanager
        from fuse_supervisor import CleanupPending
        a,raw=self.admission();g=a.install(self.roots,raw,origins=self.origins)
        pending=CleanupPending(None,b"/unused",True)
        @contextmanager
        def fault(*args):
            yield 123
            raise pending
        owner=a._manager._current
        with patch("storage_lifecycle.mounted",fault):
            with self.assertRaises(CleanupPending):
                with a.mounted(g,self.roots["src"]):pass
        self.assertEqual(owner.state,"QUARANTINED")
        a.close();self.assertGreater(self.b.used,0)
        a.reap();self.assertEqual(owner.state,"CLOSED");self.assertEqual(self.b.used,0)

    def test_global_capacity(self):
        a,raw=self.admission();g=a.install(self.roots,raw,origins=self.origins)
        used=self.b.used
        other,raw=self.admission()
        # Reserve all remaining capacity through the shared budget.
        with self.b.reserve(self.b.limit-used):
            with self.assertRaisesRegex(ValueError,"capacity"):
                other.install(self.roots,raw,origins=self.origins)
            self.assertEqual(self.b.used,self.b.limit)
        self.assertEqual(self.b.used,used)
        other.install(self.roots,raw,origins=self.origins)
        other.close()
        a.close();self.assertEqual(self.b.used,0)

    def test_cross_generation_reservation(self):
        a,raw=self.admission();g=a.install(self.roots,raw,origins=self.origins)
        used=self.b.used
        with a._manager.borrow(g):
            new=a.install(self.roots,raw,origins=self.origins)
            self.assertEqual(self.b.used,2*used)
            a.close();self.assertEqual(self.b.used,used)
        a.reap();self.assertEqual(self.b.used,0)

    def test_mount_admission_race(self):
        from unittest.mock import patch
        from contextlib import contextmanager
        import build_input_admission as module
        for action in ("replace","close"):
            with self.subTest(action=action):
                a,raw=self.admission()
                g=a.install(self.roots,raw,origins=self.origins)
                owner=a._manager._current
                original=module.mount_owner
                @contextmanager
                def interleave(o,generation,target):
                    self.assertEqual(o._borrowers,1)
                    if action=="replace":
                        a.install(self.roots,raw,origins=self.origins)
                    else:a.close()
                    with original(o,generation,target) as pid:yield pid
                with patch.object(module,"mount_owner",interleave), patch("storage_lifecycle.mounted") as mount:
                    with self.assertRaisesRegex(ValueError,"generation or admission"):
                        with a.mounted(g,self.roots["src"]):self.fail("stale mount")
                    mount.assert_not_called()
                self.assertEqual(owner.state,"CLOSED")
                a.close();a.reap();self.assertEqual(self.b.used,0)

    def test_pending_cross_generation_capacity(self):
        from unittest.mock import patch
        from contextlib import contextmanager
        from fuse_supervisor import CleanupPending
        a,raw=self.admission();g=a.install(self.roots,raw,origins=self.origins)
        owner=a._manager._current;used=self.b.used
        pending=CleanupPending(None,b"/unused",True)
        @contextmanager
        def fault(*args):
            yield 123
            raise pending
        with patch("storage_lifecycle.mounted",fault):
            with self.assertRaises(CleanupPending):
                with a.mounted(g,self.roots["src"]):pass
        new=a.install(self.roots,raw,origins=self.origins)
        self.assertNotEqual(g,new)
        with patch.object(CleanupPending,"reap",return_value=False):
            for _ in range(2):
                a.reap()
                self.assertEqual(owner.state,"QUARANTINED")
                self.assertEqual(self.b.snapshot()["states"]["QUARANTINED"],used)
                self.assertEqual(self.b.used,2*used)
            with self.b.reserve(self.b.limit-self.b.used):
                with self.assertRaisesRegex(ValueError,"capacity"):
                    a.install(self.roots,raw,origins=self.origins)
            a.close();a.reap();self.assertEqual(self.b.used,used)
        with patch.object(CleanupPending,"reap",return_value=True):
            a.reap()
        self.assertEqual(owner.state,"CLOSED")
        self.assertEqual(self.b.used,0)
