import ctypes
import os
from pathlib import Path
import signal
import socket
import tempfile
import unittest

from authority_unix_transport import request, serve, MAX_REQUEST


class ControlledAuthority:
    def __init__(self, path, event, gate):
        self.path, self.event, self.gate = path, event, gate

    def handle(self, raw):
        if raw == b"crash":
            os._exit(73)
        if raw == b"block":
            os.write(self.event, str(os.getpid()).encode() + b"\n")
            os.read(self.gate, 1)
        return b"ok:" + raw


class ResourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sock = self.root / "authority.sock"
        self.stop_r, self.stop_w = os.pipe()
        self.event_r, self.event_w = os.pipe()
        self.gate_r, self.gate_w = os.pipe()
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(self.sock))
        self.listener.listen()
        self.pid = None
        self.start()
        self.addCleanup(self.cleanup)

    def start(self):
        pid = os.fork()
        if pid == 0:
            try:
                serve(self.listener, ControlledAuthority(self.root / "db", self.event_w, self.gate_r),
                      os.getuid(), self.stop_r, max_connections=3, max_workers=1,
                      request_seconds=5)
            finally:
                os._exit(0)
        self.pid = pid

    def cleanup(self):
        if self.pid is not None:
            os.write(self.stop_w, b"S")
            os.waitpid(self.pid, 0)
            self.pid = None
        self.listener.close()
        for fd in (self.stop_r, self.stop_w, self.event_r, self.event_w, self.gate_r, self.gate_w):
            os.close(fd)

    def connect(self, raw, finish=True):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(self.sock))
        s.sendall(raw)
        if finish:
            s.shutdown(socket.SHUT_WR)
        return s

    def blocked(self):
        s = self.connect(b"block")
        line = bytearray()
        while not line.endswith(b"\n"):
            line.extend(os.read(self.event_r, 1))
        return s, int(line)

    def test_partial_blocked_capacity_and_shutdown(self):
        partial = self.connect(b"partial", finish=False)
        self.assertEqual(request(self.sock, os.getuid(), b"good"), b"ok:good")
        blocked, worker = self.blocked()
        with self.assertRaises((ValueError, OSError)):
            request(self.sock, os.getuid(), b"exhausted")
        os.write(self.stop_w, b"S")
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(self.pid, 0)[1]), 0)
        self.pid = None
        with self.assertRaises(ProcessLookupError):
            os.kill(worker, 0)
        blocked.close()
        partial.close()

    def test_oversize_and_worker_crash(self):
        with self.assertRaises((ValueError, OSError)):
            request(self.sock, os.getuid(), b"crash")
        self.assertEqual(request(self.sock, os.getuid(), b"next"), b"ok:next")
        s = self.connect(b"x" * (MAX_REQUEST + 1), finish=False)
        try:
            self.assertEqual(s.recv(1), b"")
        except ConnectionResetError:
            pass
        finally:
            s.close()
        self.assertEqual(request(self.sock, os.getuid(), b"survived"), b"ok:survived")

    def test_supervisor_crash_restart(self):
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0) != 0:
            raise OSError("subreaper unavailable")
        try:
            conn, worker = self.blocked()
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
            self.pid = None
            _, status = os.waitpid(worker, 0)
            self.assertTrue(os.WIFSIGNALED(status))
            conn.close()
            self.start()
            self.assertEqual(request(self.sock, os.getuid(), b"restart"), b"ok:restart")
        finally:
            libc.prctl(36, 0, 0, 0, 0)


if __name__ == "__main__":
    unittest.main()
