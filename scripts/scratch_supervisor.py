"""Single-generation privileged scratch supervisor and unprivileged client."""
import os
import socket
import stat
import struct
from pathlib import Path

from scratch_fd_transport import receive_directory, send_directory


def peer_uid(sock):
    return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def socket_path(uid, generation):
    if type(uid) is not int or uid <= 0 or not isinstance(generation, bytes) or len(generation) != 32:
        raise ValueError("invalid supervisor identity")
    return Path("/run") / ("tunnel-scratch-" + str(uid) + "-" + generation.hex())


def close_quarantined(volume):
    import time
    delay = 0.1
    while True:
        try:
            volume.close()
            return
        except (OSError, ValueError, __import__("subprocess").CalledProcessError) as exc:
            print("SCRATCH_QUARANTINED", repr(exc), flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 10)


from scratch_crash_recovery import reserve_global, release_global


def serve(uid, generation):
    import json
    import pwd
    import subprocess
    import tempfile
    from privileged_disk_scratch import PrivilegedBackend, private_root
    from trusted_disk_scratch import TrustedDiskScratchProvider
    from scratch_crash_recovery import recover
    private_root()
    # Restart admission first reconciles the previous generation. Busy or
    # malformed resources prevent a new supervisor from accepting work.
    recover()
    account = pwd.getpwuid(uid)
    path = socket_path(uid, generation)
    path.mkdir(mode=0o755)
    os.chmod(path, 0o755)
    base = path / "private"
    base.mkdir(mode=0o700)
    backend = PrivilegedBackend(base)
    volume = TrustedDiskScratchProvider(backend).create(generation)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    budget = None

    def drop_privileges():
        import ctypes
        os.setgroups([])
        os.setresgid(account.pw_gid, account.pw_gid, account.pw_gid)
        os.setresuid(uid, uid, uid)
        if ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0) != 0:
            raise OSError("no_new_privs")

    try:
        listener.bind(str(path / "control"))
        os.chmod(path / "control", 0o666)
        listener.listen(1)
        print("SUPERVISOR_READY", generation.hex(), flush=True)
        while True:
            conn, _ = listener.accept()
            if peer_uid(conn) == uid:
                break
            print("SUPERVISOR_REJECT_UID", peer_uid(conn), "expected", uid, flush=True)
            conn.close()
        with conn:
            request = json.loads(conn.recv(4096))
            if set(request) != {"generation", "script", "base", "python"} or request["generation"] != generation.hex():
                raise ValueError("generation mismatch")
            script, source, python = request["script"], request["base"], request["python"]
            if not all(isinstance(p, str) and p.startswith("/") and len(p) < 1024 for p in (script, source, python)):
                raise ValueError("worker paths")
            budget = reserve_global(generation, uid)
            backend.guard_fd = budget
            volume.open()
            os.chmod(base, 0o711)
            os.chmod(volume.handle.directory, 0o711)
            os.chown(volume.root, uid, -1)
            os.chmod(volume.root, 0o700)
            fd = os.open(volume.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with parent, child, tempfile.TemporaryFile() as log:
                try:
                    # The child executes user code only after permanently dropping
                    # all root credentials. It inherits this private mount namespace.
                    proc = subprocess.Popen(
                        [python, script, "--connected", source,
                         str(child.fileno()), generation.hex(), str(uid)],
                        pass_fds=(child.fileno(),), preexec_fn=drop_privileges,
                        cwd="/", env={"PATH":"/usr/bin:/bin", "HOME":account.pw_dir,
                                      "LANG":"C.UTF-8"}, stdout=log, stderr=log)
                    child.close()
                    send_directory(parent, fd, generation)
                finally:
                    os.close(fd)
                message = parent.recv(32)
                if message not in (b"", generation):
                    raise ValueError("invalid cleanup request")
                if message:
                    # The worker's mount namespace may still pin the volume.
                    # Transfer cleanup ownership before waiting for its exit.
                    parent.sendall(b"TRANSFERRED" + generation)
                status = proc.wait()
                close_quarantined(volume)
                log.seek(0)
                output = log.read(24000).decode("utf-8", "replace")
                conn.sendall(json.dumps({"status":status, "output":output}).encode())
    finally:
        listener.close()
        close_quarantined(volume)
        if budget is not None:
            release_global(budget)
        (path / "control").unlink(missing_ok=True)
        base.rmdir()
        path.rmdir()


class ConnectedScratch:
    def __init__(self, uid, nonce, control, directory):
        self.uid, self.generation = uid, nonce
        self.state, self.conn, self.fd = "NEW", None, None
        self.control = control
        self.directory = directory

    def open(self):
        if self.state != "NEW":
            raise ValueError("already opened")
        self.conn = socket.socket(fileno=self.control)
        self.fd = self.directory
        self.state = "ACTIVE"


    def close(self):
        if self.state == "TRANSFERRED":
            return
        self.state = "QUARANTINED"
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.conn is None:
            raise RuntimeError("cleanup ownership unavailable")
        self.conn.sendall(self.generation)
        if self.conn.recv(64) != b"TRANSFERRED" + self.generation:
            raise RuntimeError("cleanup ownership transfer unconfirmed")
        self.conn.close()
        self.conn = None
        self.state = "TRANSFERRED"


class ConnectedProvider:
    def __init__(self, uid, generation, nonce, control, directory):
        self.uid, self.generation, self.nonce = uid, generation, nonce
        self.used = False
        self.control, self.directory = control, directory

    def create(self, generation):
        if generation != self.generation or self.used:
            raise ValueError("generation mismatch")
        self.used = True
        return ConnectedScratch(self.uid, self.nonce, self.control, self.directory)


