"""Real local integrated build launch using a static diagnostic Go stand-in."""
import hashlib,os,subprocess
from pathlib import Path
from build_input_admission_test import AdmissionTest
from dependency_cache_sealing import inventory
from source_provenance import canonical
from isolated_build import BuildExecutor
from trusted_launcher import seal
from toolchain_storage import Budget

def fault_cases(e, g, t, raw, base, budget):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from storage_lifecycle import mounted
    import unified_executor
    from fuse_supervisor import CleanupPending

    a = e.inputs
    for kind in ("process", "mount"):
        owner = a._manager._current
        sealed = t.b.used
        ready = False
        pending = SimpleNamespace(reap=lambda: ready)

        def process_fault(owner, generation, *args):
            owner.retain_pending(generation, pending)
            raise RuntimeError("injected process cleanup")

        mount_pending = CleanupPending(None, b"", True)

        @contextmanager
        def mount_fault(*args):
            with mounted(*args) as pid:
                yield pid
            raise mount_pending

        invoke = process_fault if kind == "process" else Mock(return_value=b"")
        mount = mounted if kind == "process" else mount_fault
        try:
            with patch.object(unified_executor, "_invoke", invoke), patch("storage_lifecycle.mounted", mount):
                e.execute(g)
        except RuntimeError as exc:
            if kind == "process":
                assert str(exc) == "injected process cleanup"
            else:
                assert exc is mount_pending
        else:
            raise AssertionError("missing cleanup failure")
        with patch.object(mount_pending, "reap", lambda: ready):
            g = a.install(t.roots, raw, origins=t.origins)
            for _ in range(2):
                e.reap()
                assert owner.state == "QUARANTINED"
                assert budget.used == e.limit and t.b.used == 2 * sealed
            assert e.execute(g) == b"integrated build probe\n"
            assert budget.used == e.limit
            ready = True
            e.reap()
            e.reap()
        assert owner.state == "CLOSED"
        assert budget.used == 0 and t.b.used == sealed
        print(kind, "cleanup and cross-generation reservation PASS", flush=True)

    run = subprocess.run

    def fail_umount(args, *positional, **kwargs):
        if args[0] == "umount":
            raise subprocess.CalledProcessError(1, args)
        return run(args, *positional, **kwargs)

    with patch.object(subprocess, "run", side_effect=fail_umount):
        try:
            e.execute(g)
        except subprocess.CalledProcessError as exc:
            assert exc.cmd[0] == "umount"
        else:
            raise AssertionError("missing workspace cleanup failure")
        assert budget.used == e.limit
        try:
            e.reap()
        except subprocess.CalledProcessError:
            pass
        else:
            raise AssertionError("missing repeated workspace cleanup failure")
        assert budget.used == e.limit
    e.reap()
    e.reap()
    assert budget.used == 0 and not list(base.glob("build-*"))
    print("workspace unmount retry PASS", flush=True)

    g = a.install(t.roots, raw, origins=t.origins)
    target = base / "build-collision-mount"
    target.mkdir()
    try:
        with patch("uuid.uuid4", return_value=SimpleNamespace(hex="collision")):
            try:
                e.execute(g)
            except FileExistsError as exc:
                assert Path(exc.filename) == target
            else:
                raise AssertionError("existing mount target accepted")
        assert target.is_dir() and budget.used == 0
        assert not (base / "build-collision").exists()
    finally:
        target.rmdir()
    print("mount target ownership PASS", flush=True)

def main():
    t=AdmissionTest();t.setUp()
    try:
        base=Path(t.t.name)
        source=base/"probe.c"
        source.write_text('#include <stdio.h>\n#include <unistd.h>\n#include <string.h>\nint main(int argc,char **argv){if(argc>1 && !strcmp(argv[argc-1],"fault-pause")){puts("ACTIVE");fflush(stdout);for(;;)pause();}FILE *f=fopen("/work/tunnel-client","w");if(!f)return 2;fputs("ok",f);fclose(f);puts("integrated build probe");return 0;}')
        subprocess.run(["cc","-static",str(source),"-o",str(t.roots["go"]/"bin/go")],check=True)
        t.m["files"]["go"]=inventory(t.roots["go"])
        t.origins["go"]=canonical({"view":"go","files":t.m["files"]["go"],"directories":["bin"]})
        t.m["origins"]["go"]=hashlib.sha256(t.origins["go"]).hexdigest()
        t.b=Budget(32*1048576)
        # Per-view limits must accommodate the static probe.
        from build_input_admission import BuildInputs
        raw=canonical(t.m)
        a=BuildInputs(hashlib.sha256(raw).hexdigest(),t.b,{k:8*1048576 for k in t.roots},origin_pins=t.m["origins"])
        g=a.install(t.roots,raw,origins=t.origins)
        binary=base/"audit"
        subprocess.run(["cc","-static",str(Path(__file__).with_name("mount_audit_launcher.c")),"-o",str(binary)],check=True)
        data=binary.read_bytes();digest=hashlib.sha256(data).hexdigest();fd=seal(data,digest)
        budget=Budget(2*1048576)
        try:
            try:BuildExecutor(a,base,budget,1048576,launcher_fd=fd,launcher_digest="0"*64)
            except ValueError:print("wrong launcher digest PASS")
            else:raise AssertionError("wrong digest accepted")
            e=BuildExecutor(a,base,budget,1048576,launcher_fd=fd,launcher_digest=digest)
        finally:os.close(fd)
        try:
            assert e.execute(g)==b"integrated build probe\n"
            assert budget.used==0
            assert not list(base.glob("build-*"))
            print("real FUSE launcher workspace and FD ownership PASS")
            def verify(path):
                assert budget.used == e.limit
                return path.read_bytes()

            assert e.execute(g, verify_output=verify) == b"ok"

            def reject(path):
                assert verify(path) == b"ok"
                raise ValueError("fixture artifact rejected")

            try:
                e.execute(g, verify_output=reject)
            except ValueError as exc:
                assert str(exc) == "fixture artifact rejected"
            else:
                raise AssertionError("verification failure was suppressed")
            assert budget.used == 0 and not list(base.glob("build-*"))
            print("output verification and rejection cleanup PASS")

            with budget.reserve(budget.limit):
                try:e.execute(g)
                except ValueError:print("workspace capacity PASS")
                else:raise AssertionError("capacity accepted")
            fault_cases(e, g, t, raw, base, budget)
        finally:e.close()
        assert t.b.used==budget.used==0
        print("shutdown cleanup PASS")
    finally:t.doCleanups()
if __name__=="__main__":main()
