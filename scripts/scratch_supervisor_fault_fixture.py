"""Root-only disposable fault drill inside a private mount namespace."""
import os
import pwd
import signal
import socket
import subprocess

from privileged_disk_scratch import PrivilegedBackend, private_root
from scratch_fd_transport import receive_directory, send_directory
from scratch_supervisor import reserve_global, release_global, close_quarantined
from trusted_disk_scratch import TrustedDiskScratchProvider
import tempfile


def run(uid):
    private_root()
    gid = pwd.getpwuid(uid).pw_gid
    base = tempfile.mkdtemp(prefix="tunnel-fault-", dir="/run")
    provider = TrustedDiskScratchProvider(PrivilegedBackend(base))
    for index, sig in enumerate((signal.SIGTERM, signal.SIGKILL), 1):
        generation = index.to_bytes(32, "big")
        budget = reserve_global(generation)
        volume = provider.create(generation)
        pid = None
        try:
            volume.open()
            fd = os.open(volume.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            pid = os.fork()
            if pid == 0:
                parent.close()
                os.close(fd)
                os.close(volume.image_fd)
                os.close(volume.loop_fd)
                os.close(budget)
                os.setgroups([])
                os.setresgid(gid, gid, gid)
                os.setresuid(uid, uid, uid)
                received = receive_directory(child, generation, 0)
                child.sendall(b"READY")
                signal.pause()
                os.close(received)
                os._exit(0)
            child.close()
            try:
                send_directory(parent, fd, generation)
                assert parent.recv(32) == b"READY"
            finally:
                os.close(fd)
                parent.close()
            try:
                other = reserve_global(bytes(32))
            except BlockingIOError:
                pass
            else:
                release_global(other)
                raise AssertionError("cross-generation admission was not blocked")
            try:
                volume.close()
            except subprocess.CalledProcessError:
                assert volume.state == "QUARANTINED"
            else:
                raise AssertionError("busy mount was released")
            os.kill(pid, sig)
            _, status = os.waitpid(pid, 0)
            pid = None
            assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == sig
            close_quarantined(volume)
            assert volume.state == "CLOSED"
            print("PASS", sig.name, "busy-unmount quarantine, generation fence, recovery", flush=True)
        finally:
            if pid:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
            close_quarantined(volume)
            release_global(budget)
    os.rmdir(base)
    print("FAULT_ACCEPTANCE_PASS", flush=True)


if __name__ == "__main__":
    import sys
    run(int(sys.argv[1]))
