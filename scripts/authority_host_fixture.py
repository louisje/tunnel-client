"""Run a disposable systemd user unit and inspect effective kernel controls."""
import errno
import json
import os
from pathlib import Path
import resource
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_host_policy import enforce, inspect


def inside():
    report = inspect()
    print("EFFECTIVE", json.dumps(report, sort_keys=True), flush=True)
    assert report["swap"] == "0"
    assert int(report["memory"]) <= 64 << 20
    assert int(report["pids"]) <= 8
    assert report["nofile"] <= 64 and report["noNewPrivs"] == 1 and report["effectiveCaps"] == 0
    children = []
    r, w = os.pipe()
    try:
        while len(children) < 16:
            try:
                pid = os.fork()
            except OSError as exc:
                assert exc.errno == errno.EAGAIN
                break
            if pid == 0:
                os.close(w)
                os.read(r, 1)
                os._exit(0)
            children.append(pid)
        assert len(children) < 16
        print("PASS kernel task limit", len(children), flush=True)
    finally:
        os.close(w)
        os.close(r)
        for pid in children:
            os.waitpid(pid, 0)
    try:
        enforce(memory=64 << 20, pids=8, cpu_percent=50, nofile=64)
    except ValueError as exc:
        # User managers may lack CPU delegation. This is a gate failure,
        # never evidence that the production CPU limit is effective.
        assert report["cpu"] is None or report["cpu"].split()[0] == "max"
        assert "cpu" in str(exc)
        print("PRODUCTION_GATE_BLOCKED", str(exc), flush=True)
    else:
        print("PASS effective host policy", flush=True)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "inside":
        inside()
        return
    unit = "l7-authority-fixture-" + str(os.getpid())
    subprocess.run(["systemd-run", "--user", "--wait", "--pipe", "--collect",
                    "--unit=" + unit, "-p", "MemoryMax=64M", "-p", "TasksMax=8",
                    "-p", "MemorySwapMax=0", "-p", "CPUQuota=50%", "-p", "LimitNOFILE=64", "-p", "NoNewPrivileges=yes",
                    "/usr/bin/python3.11", "-I", "-B", str(Path(__file__).resolve()), "inside"],
                   check=True)


if __name__ == "__main__":
    main()
