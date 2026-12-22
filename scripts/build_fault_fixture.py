"""Real small-build cancellation and daemon-crash recovery, not runtime build acceptance."""
import os, signal, subprocess, threading, time, select
from contextlib import contextmanager
from unittest.mock import patch
import build_executor_fixture as fixture
import build_input_admission as admission


def faults(e, g, t, raw, base, budget):
    real_mount = admission.mount_owner
    real_launch = subprocess.Popen
    sealed = t.b.used
    for mode in ("cancel", "crash"):
        event = threading.Event()
        daemon = []
        launched = []
        @contextmanager
        def mount(*args):
            with real_mount(*args) as pid:
                daemon.append(pid)
                yield pid
        def launch(args, *a, **kw):
            proc = real_launch(args, *a, **kw)
            if args[0] != "/usr/bin/bwrap":
                return proc
            launched.append(proc)
            try:
                assert select.select([proc.stdout], [], [], 3)[0], "active barrier timeout"
                assert proc.stdout.readline() == b"ACTIVE\n", "active barrier marker"
                if mode == "cancel":
                    event.set()
                else:
                    os.kill(daemon[0], signal.SIGKILL)
                    deadline = time.monotonic() + 3
                    while not os.waitid(os.P_PID, daemon[0], os.WEXITED | os.WNOHANG | os.WNOWAIT):
                        if time.monotonic() >= deadline:
                            raise AssertionError("daemon exit barrier")
                        time.sleep(.01)
            except BaseException:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                raise
            return proc
        # The static probe pauses only in this fixture's fault invocation.
        import isolated_build
        original = isolated_build.command
        def command(*a, **kw):
            return original(*a, **kw) + ["fault-pause"]
        with patch.object(admission, "mount_owner", mount), patch.object(subprocess, "Popen", launch), patch.object(isolated_build, "command", command):
            try:
                e.execute(g, cancel=event, verify_output=lambda _: (_ for _ in ()).throw(AssertionError("fault output accepted")))
            except RuntimeError as exc:
                assert ("cancelled" if mode == "cancel" else "daemon exited") in str(exc), str(exc)
            else:
                raise AssertionError("fault accepted")
        assert len(launched) == 1 and launched[0].returncode is not None
        e.reap()
        assert budget.used == 0 and not list(base.glob("build-*"))
        g = e.inputs.install(t.roots, raw, origins=t.origins)
        assert t.b.used == sealed
        assert e.execute(g, verify_output=lambda p: p.read_bytes()) == b"ok"
        assert budget.used == 0
        print(mode, "real build fault and replacement recovery PASS", flush=True)


if __name__ == "__main__":
    fixture.fault_cases = faults
    fixture.main()
