"""Bounded Linux Unix-domain transport. One disposable worker per admitted request."""
import ctypes
import os
import selectors
import signal
import socket
import struct
import time
from authority_protected_storage import storage_lock

MAX_REQUEST = 40000
MAX_RESPONSE = 40000
MAX_CONNECTIONS = 16
MAX_WORKERS = 4
REQUEST_SECONDS = 5.0


def peer_uid(sock):
    return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                              struct.calcsize("3i")))[1]


def receive(sock, limit):
    data = bytearray()
    while True:
        chunk = sock.recv(min(8192, limit + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
        if len(data) > limit:
            raise ValueError("authority frame too large")


def request(path, expected_uid, payload):
    if len(payload) > MAX_REQUEST:
        raise ValueError("authority request too large")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(REQUEST_SECONDS)
        sock.connect(os.fspath(path))
        if peer_uid(sock) != expected_uid:
            raise ValueError("authority peer UID mismatch")
        sock.sendall(payload)
        sock.shutdown(socket.SHUT_WR)
        response = receive(sock, MAX_RESPONSE)
        if not response:
            raise ValueError("authority rejected request")
        return response


def serve(listener, authority, expected_uid, stop_fd, before_reply=lambda: True, *,
          max_connections=MAX_CONNECTIONS, max_workers=MAX_WORKERS,
          request_seconds=REQUEST_SECONDS):
    if max_connections < 1 or not 1 <= max_workers <= max_connections or request_seconds <= 0:
        raise ValueError("invalid authority limits")
    with storage_lock(authority.path):
        return _serve(listener, authority, expected_uid, stop_fd, before_reply,
                      max_connections, max_workers, request_seconds)


def _serve(listener, authority, expected_uid, stop_fd, before_reply,
           max_connections, max_workers, request_seconds):
    selector = selectors.DefaultSelector()
    connections = {}
    listener.setblocking(False)
    listener.listen(max_connections)
    selector.register(listener, selectors.EVENT_READ, "listen")
    selector.register(stop_fd, selectors.EVENT_READ, "stop")

    def unregister(obj):
        try:
            selector.unregister(obj)
        except (KeyError, ValueError):
            pass

    def reap(pid, kill=False):
        if pid is None:
            return
        if kill:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        while True:
            try:
                os.waitpid(pid, 0)
                return
            except InterruptedError:
                continue
            except ChildProcessError:
                return

    def close(conn):
        state = connections.pop(conn, None)
        if state is None:
            return
        unregister(conn)
        conn.close()
        if state["pipe"] is not None:
            unregister(state["pipe"])
            os.close(state["pipe"])
        reap(state["pid"], kill=True)

    def worker_count():
        return sum(s["pid"] is not None for s in connections.values())

    def dispatch(conn, state):
        if worker_count() >= max_workers:
            close(conn)
            return
        unregister(conn)
        r, w = os.pipe()
        parent = os.getpid()
        pid = os.fork()
        if pid == 0:
            try:
                os.setsid()
                def parent_died(signum, frame):
                    os.killpg(os.getpgrp(), signal.SIGKILL)
                signal.signal(signal.SIGTERM, parent_died)
                libc = ctypes.CDLL(None, use_errno=True)
                if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
                    os._exit(1)
                if os.getppid() != parent:
                    parent_died(None, None)
                os.close(r)
                selector.close()
                listener.close()
                os.close(stop_fd)
                for other, entry in connections.items():
                    other.close()
                    if entry["pipe"] is not None:
                        os.close(entry["pipe"])
                reply = authority.handle(bytes(state["input"]))
                if len(reply) > MAX_RESPONSE or not before_reply():
                    reply = b""
                view = memoryview(reply)
                while view:
                    n = os.write(w, view)
                    view = view[n:]
            except BaseException:
                pass
            finally:
                os.close(w)
                os._exit(0)
        os.close(w)
        os.set_blocking(r, False)
        state.update(pid=pid, pipe=r, output=bytearray())
        selector.register(r, selectors.EVENT_READ, ("worker", conn))

    try:
        while True:
            now = time.monotonic()
            for conn, state in list(connections.items()):
                if now >= state["deadline"]:
                    close(conn)
            deadline = min((s["deadline"] for s in connections.values()), default=None)
            events = selector.select(None if deadline is None else max(0, deadline - time.monotonic()))
            if any(key.data == "stop" for key, _ in events):
                return
            for key, mask in events:
                if key.data == "listen":
                    try:
                        conn, _ = listener.accept()
                    except BlockingIOError:
                        continue
                    conn.setblocking(False)
                    if len(connections) >= max_connections or peer_uid(conn) != expected_uid:
                        conn.close()
                        continue
                    connections[conn] = dict(input=bytearray(), output=None, pipe=None, pid=None,
                                             deadline=time.monotonic() + request_seconds)
                    selector.register(conn, selectors.EVENT_READ, ("client", conn))
                    continue
                kind, conn = key.data
                state = connections.get(conn)
                if state is None:
                    continue
                try:
                    if kind == "client" and mask & selectors.EVENT_READ:
                        chunk = conn.recv(min(8192, MAX_REQUEST + 1 - len(state["input"])))
                        if chunk:
                            state["input"].extend(chunk)
                            if len(state["input"]) > MAX_REQUEST:
                                close(conn)
                        else:
                            dispatch(conn, state)
                    elif kind == "worker":
                        chunk = os.read(state["pipe"], min(8192, MAX_RESPONSE + 1 - len(state["output"])))
                        if chunk:
                            state["output"].extend(chunk)
                            if len(state["output"]) > MAX_RESPONSE:
                                close(conn)
                        else:
                            unregister(state["pipe"])
                            os.close(state["pipe"])
                            state["pipe"] = None
                            reap(state["pid"])
                            state["pid"] = None
                            if not state["output"]:
                                close(conn)
                            else:
                                selector.register(conn, selectors.EVENT_WRITE, ("send", conn))
                    elif kind == "send":
                        n = conn.send(state["output"])
                        del state["output"][:n]
                        if not state["output"]:
                            close(conn)
                except BlockingIOError:
                    continue
                except (OSError, ValueError):
                    close(conn)
    finally:
        for conn in list(connections):
            close(conn)
        selector.close()
