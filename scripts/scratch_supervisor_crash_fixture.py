"""Disposable root-only SIGKILL and restart drill for the real supervisor."""
import ctypes
import json
import os
import pwd
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scratch_crash_recovery import RecoveryPending, recover, reserve_global, release_global
from scratch_fd_transport import receive_directory
from scratch_supervisor import serve, socket_path


def drop(uid):
    os.setgroups([])
    os.setgid(pwd.getpwuid(uid).pw_gid)
    os.setuid(uid)


def connected(base, control, nonce):
    with socket.socket(fileno=control) as sock:
        fd = receive_directory(sock, nonce, 0)
        try:
            # The worker deliberately retains the mounted descriptor.
            with open(Path(base) / "ready", "x") as f:
                f.write(str(os.getpid()))
            signal.pause()
        finally:
            os.close(fd)


def client(uid, nonce, base):
    drop(uid)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        sock.connect(str(socket_path(uid, nonce) / "control"))
        sock.sendall(json.dumps(dict(generation=nonce.hex(), script=str(Path(__file__).resolve()),
                                     base=base, python=sys.executable)).encode())
        sock.recv(65536)


def restart_supervisor(uid, nonce):
    pid = os.fork()
    if pid == 0:
        if ctypes.CDLL(None, use_errno=True).unshare(0x00020000) != 0:
            os._exit(90)
        subprocess.run(["/usr/bin/mount", "--make-rprivate", "/"], check=True)
        try:
            serve(uid, nonce)
        except RecoveryPending:
            os._exit(75)
        except ValueError as exc:
            if str(exc) == "generation mismatch":
                os._exit(0)
            raise
        os._exit(91)
    return pid


def reject_probe(uid, nonce):
    pid = os.fork()
    if pid == 0:
        drop(uid)
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
            sock.connect(str(socket_path(uid, nonce) / "control"))
            sock.sendall(b"{}")
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


def restart_recovery():
    return subprocess.run([sys.executable, str(Path(__file__).resolve()), "--recover"],
                          capture_output=True, text=True)


def run(uid):
    from privileged_disk_scratch import private_root
    private_root()
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
        raise OSError("subreaper required")
    nonce = os.urandom(32)
    base = tempfile.mkdtemp(prefix="tunnel-crash-fixture-", dir="/run")
    os.chown(base, uid, pwd.getpwuid(uid).pw_gid)
    supervisor = os.fork()
    if supervisor == 0:
        if ctypes.CDLL(None, use_errno=True).unshare(0x00020000) != 0:
            os._exit(90)
        subprocess.run(["/usr/bin/mount", "--make-rprivate", "/"], check=True)
        serve(uid, nonce)
        os._exit(0)
    client_pid = worker = None
    try:
        deadline = time.monotonic() + 30
        while not (socket_path(uid, nonce) / "control").exists():
            if time.monotonic() > deadline or os.waitpid(supervisor, os.WNOHANG)[0]:
                raise RuntimeError("supervisor startup failed")
            time.sleep(.05)
        client_pid = os.fork()
        if client_pid == 0:
            client(uid, nonce, base)
            os._exit(0)
        ready = Path(base) / "ready"
        while not ready.exists():
            if time.monotonic() > deadline:
                raise RuntimeError("worker readiness timed out")
            time.sleep(.05)
        worker = int(ready.read_text())
        children = Path(f"/proc/{supervisor}/task/{supervisor}/children").read_text().split()
        if str(worker) not in children:
            raise RuntimeError("worker identity mismatch")
        os.kill(supervisor, signal.SIGKILL)
        _, status = os.waitpid(supervisor, 0)
        supervisor = None
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
        try:
            reserve_global(os.urandom(32), uid)
        except RecoveryPending:
            print("PASS durable generation fence after supervisor SIGKILL", flush=True)
        else:
            raise AssertionError("generation fence missing")
        attempt = restart_recovery()
        if attempt.returncode != 75:
            raise AssertionError("pinned volume was not quarantined: " + attempt.stderr)
        probe = restart_supervisor(uid, os.urandom(32))
        assert os.waitstatus_to_exitcode(os.waitpid(probe, 0)[1]) == 75
        print("PASS live worker quarantined during supervisor restart", flush=True)
        os.kill(worker, signal.SIGKILL)
        os.waitpid(worker, 0)
        worker = None
        deadline = time.monotonic() + 15
        while True:
            nonce2 = os.urandom(32)
            probe = restart_supervisor(uid, nonce2)
            control = socket_path(uid, nonce2) / "control"
            while not control.exists():
                exited, status = os.waitpid(probe, os.WNOHANG)
                if exited:
                    if os.waitstatus_to_exitcode(status) != 75 or time.monotonic() > deadline:
                        raise RuntimeError("supervisor restart failed")
                    break
                time.sleep(.05)
            else:
                reject_probe(uid, nonce2)
                assert os.waitstatus_to_exitcode(os.waitpid(probe, 0)[1]) == 0
                break
            time.sleep(.1)
        attempt = restart_recovery()
        assert attempt.returncode == 0 and attempt.stdout.strip() == "EMPTY"
        next_lock = reserve_global(os.urandom(32), uid)
        release_global(next_lock)
        print("PASS verified loop detach, cleanup and next generation", flush=True)
    finally:
        for pid in (worker, supervisor):
            if pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
                except (ProcessLookupError, ChildProcessError):
                    pass
        if client_pid:
            os.waitpid(client_pid, 0)
        (Path(base) / "ready").unlink(missing_ok=True)
        os.rmdir(base)


if __name__ == "__main__":
    if sys.argv[1] == "--connected":
        connected(sys.argv[2], int(sys.argv[3]), bytes.fromhex(sys.argv[4]))
    elif sys.argv[1] == "--recover":
        try:
            print(recover(), flush=True)
        except RecoveryPending as exc:
            print(str(exc), file=sys.stderr, flush=True)
            sys.exit(75)
    else:
        run(int(sys.argv[1]))
