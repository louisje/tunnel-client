"""Rootless Linux UID-isolation acceptance. Fails explicitly if mapping is unavailable."""
import ctypes
import errno
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile

from authority_checkpoint_store import CheckpointStore
from authority_protected_storage import verify_deployment
from authority_deployment import FILES
from authority_unix_transport import request, serve
from protected_rollback import ProtectedTransaction
from rollback_authority import AuthorityClient, AuthorityServer, ZERO, sha, sign
from rollback_transaction import digest
from source_provenance import canonical

libc = ctypes.CDLL(None, use_errno=True)


def checked(result, operation):
    if result != 0:
        raise OSError(ctypes.get_errno(), operation)


def subrange(path, user):
    for line in Path(path).read_text().splitlines():
        name, start, count = line.split(":")
        if name == user and int(count) >= 2:
            return int(start)
    raise RuntimeError("subordinate ID allocation required")


def map_namespace():
    uid, gid = os.getuid(), os.getgid()
    user = pwd.getpwuid(uid).pw_name
    subuid, subgid = subrange("/etc/subuid", user), subrange("/etc/subgid", user)
    ready_r, ready_w = os.pipe()
    go_r, go_w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(ready_r)
        os.close(go_w)
        checked(libc.unshare(0x10000000), "unshare user namespace")
        os.write(ready_w, b"R")
        os.close(ready_w)
        if os.read(go_r, 1) != b"G":
            os._exit(1)
        os.close(go_r)
        return
    os.close(ready_w)
    os.close(go_r)
    if os.read(ready_r, 1) != b"R":
        raise RuntimeError("user namespace unavailable")
    os.close(ready_r)
    try:
        subprocess.run(["newuidmap", str(pid), "0", str(uid), "1", "1", str(subuid), "2"], check=True)
        Path(f"/proc/{pid}/setgroups").write_text("deny")
        subprocess.run(["newgidmap", str(pid), "0", str(gid), "1", "1", str(subgid), "2"], check=True)
        os.write(go_w, b"G")
    finally:
        os.close(go_w)
    sys.exit(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))


def drop_bounds():
    # Drop the bounding set before clearing effective/permitted capabilities.
    for cap in range(64):
        result = libc.prctl(24, cap, 0, 0, 0)  # PR_CAPBSET_DROP
        if result and ctypes.get_errno() != errno.EINVAL:
            checked(result, "drop capability")


def drop_caps():
    drop_bounds()
    clear_caps()


def clear_caps():
    class Header(ctypes.Structure):
        _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]
    class Data(ctypes.Structure):
        _fields_ = [("effective", ctypes.c_uint32), ("permitted", ctypes.c_uint32),
                    ("inheritable", ctypes.c_uint32)]
    header = Header(0x20080522, 0)
    data = (Data * 2)()
    checked(libc.capset(ctypes.byref(header), data), "clear capabilities")
    checked(libc.prctl(38, 1, 0, 0, 0), "no new privileges")


def keys(directory, name):
    key, pub = directory / (name + ".pem"), directory / (name + ".pub")
    subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)],
                   check=True, capture_output=True)
    key.chmod(0o600)
    subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)],
                   check=True, capture_output=True)
    raw = subprocess.run(["openssl", "pkey", "-pubin", "-in", str(pub), "-outform", "DER"],
                         check=True, capture_output=True).stdout[-32:]
    return key, pub, raw


def isolated():
    if os.getuid() != 0 or os.getgid() != 0:
        raise RuntimeError("namespace mapping failed")
    base = Path(tempfile.mkdtemp(prefix="l7-uid-"))
    os.chown(base, 2, 2)
    base.chmod(0o755)
    client = base / "client"
    client.mkdir(mode=0o700)
    remote = base / "authority"
    remote.mkdir()
    os.chown(remote, 1, 1)
    remote.chmod(0o755)
    private = remote / "private"
    private.mkdir(mode=0o700)
    artifact, pub, _ = keys(client, "artifact")
    writer, _, writer_pub = keys(client, "writer")
    receipt, _, receipt_pub = keys(private, "receipt")
    registry = sha(b"isolated UID L7 registry")
    db = private / "checkpoint.sqlite"
    CheckpointStore.provision(db, registry, ZERO)
    protected_object = private / ("object-" + sha(b"protected runtime fixture"))
    protected_object.write_bytes(b"protected runtime fixture")
    protected_object.chmod(0o600)
    for p in [private, *private.iterdir()]:
        os.chown(p, 1, 1)
    # Deploy a pinned, read-only code tree owned by a third UID.
    deployment = base / "deployment"
    deployment.mkdir()
    names = (*FILES, "isolated_authority_entry.py")
    source = Path(__file__).parent
    manifest = canonical({name: sha((source / name).read_bytes()) for name in names})
    for name in names:
        dest = deployment / name
        dest.write_bytes((source / name).read_bytes())
        os.chown(dest, 2, 2)
        dest.chmod(0o444)
    os.chown(deployment, 2, 2)
    deployment.chmod(0o555)
    verify_deployment(deployment, manifest, sha(manifest), 2)
    socket_path = remote / "authority.sock"
    ready_r, ready_w = os.pipe()
    stop_r, stop_w = os.pipe()
    drop_r, drop_w = os.pipe()
    stopped_r, stopped_w = os.pipe()
    server = os.fork()
    if server == 0:
        os.close(ready_r)
        os.close(stop_w)
        os.close(drop_w)
        os.close(stopped_r)
        drop_bounds()
        os.setresgid(1, 1, 1)
        os.setresuid(1, 1, 1)
        clear_caps()
        for fd in (ready_w, stop_r, drop_r, stopped_w):
            os.set_inheritable(fd, True)
        bootstrap = "import sys;sys.path.insert(0,sys.argv[1]);from isolated_authority_entry import main;main(sys.argv[2:])"
        os.execv("/usr/bin/python3.11", ["/usr/bin/python3.11", "-I", "-B", "-c", bootstrap,
                 str(deployment), str(db), registry, str(receipt), writer_pub.hex(),
                 str(socket_path), *map(str, (ready_w, stop_r, drop_r, stopped_w))])
    os.close(ready_w)
    os.close(stop_r)
    os.close(drop_r)
    if os.read(ready_r, 1) != b"R":
        raise RuntimeError("authority did not start")
    os.close(ready_r)
    test = os.fork()
    if test == 0:
        drop_caps()
        for label, action in (
            ("private-key", lambda: receipt.read_bytes()),
            ("journal-write", lambda: db.open("r+b")),
            ("protected-directory", lambda: (private / "replacement").write_bytes(b"x")),
            ("socket-replacement", lambda: socket_path.unlink()),
            ("protected-object", lambda: protected_object.write_bytes(b"replacement")),
            ("deployed-code", lambda: (deployment / "isolated_authority_entry.py").write_bytes(b"replacement")),
        ):
            try:
                action()
            except PermissionError:
                print("DENIED", label, flush=True)
            else:
                raise AssertionError("unexpected access: " + label)
        transport = lambda raw: request(socket_path, 1, raw)
        auth = AuthorityClient(registry, receipt_pub, lambda raw: sign(writer, raw), transport)
        for target in ("current", "previous"):
            binary = client / target
            binary.write_bytes(("fixture " + target).encode())
            manifest = client / (target + ".json")
            raw = canonical(dict(target=target, sha256=digest(binary)))
            manifest.write_bytes(raw)
            Path(str(manifest) + ".sig").write_bytes(sign(artifact, raw))
        tx = ProtectedTransaction(client, pub, lambda p: bool(p.read_bytes()),
                                  key_sha256=digest(pub), authority=auth, writer_key=writer_pub,
                                  max_objects=2)
        with tx.lock():
            obj = tx.switch("current")
            tx.save(dict(active="current", object=obj, generation=0, pending=None))
        assert tx.activate("previous", 0)["generation"] == 1
        assert tx.probe_active()
        print("PASS authenticated activation", flush=True)
        try:
            request(socket_path, 0, b"invalid")
        except ValueError:
            print("PASS peer UID rejection", flush=True)
        else:
            raise AssertionError("peer UID mismatch accepted")
        # A fresh process dies after external commit, before local commit.
        pid = os.fork()
        if pid == 0:
            tx.barrier = lambda point: os._exit(74) if point == "external-commit" else None
            tx.activate("current", 1)
            os._exit(99)
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 74
        assert tx.recover()["active"] == "previous"
        print("PASS independent crash recovery", flush=True)
        # Two separate writers compete for the same generation.
        children = []
        with tx.lock() as held:
            for _ in range(2):
                r, w = os.pipe()
                pid = os.fork()
                if pid == 0:
                    os.close(r)
                    os.close(held.fileno())
                    os.write(w, b"R")
                    os.close(w)
                    try:
                        tx.activate("current", 1)
                    except ValueError as exc:
                        os._exit(2 if "stale generation" in str(exc) else 99)
                    os._exit(0)
                os.close(w)
                assert os.read(r, 1) == b"R"
                os.close(r)
                children.append(pid)
        assert sorted(os.waitstatus_to_exitcode(os.waitpid(p, 0)[1]) for p in children) == [0, 2]
        print("PASS cross-process CAS", flush=True)
        # A third signed object must not bypass the object limit.
        (client / "previous").write_bytes(b"third object")
        raw = canonical(dict(target="previous", sha256=digest(client / "previous")))
        (client / "previous.json").write_bytes(raw)
        (client / "previous.json.sig").write_bytes(sign(artifact, raw))
        try:
            tx.activate("previous", 2)
        except ValueError as exc:
            assert "capacity exhausted" in str(exc)
        else:
            raise AssertionError("capacity bypass")
        print("PASS capacity exhaustion", flush=True)
        tx.collect()
        # Lose the reply after the authority has committed the pending journal.
        tx.barrier = lambda point: os.write(drop_w, b"D") if point == "local-pending" else None
        try:
            tx.activate("previous", 2)
        except ValueError as exc:
            assert "rejected request" in str(exc)
        else:
            raise AssertionError("lost response unexpectedly delivered")
        tx.barrier = lambda point: None
        assert tx.recover()["pending"] is None
        assert tx.probe_active()
        print("PASS lost response and crash recovery", flush=True)
        try:
            request(remote / "missing.sock", 1, b"offline")
        except FileNotFoundError:
            print("PASS authority offline fail-closed", flush=True)
        else:
            raise AssertionError("missing authority accepted")
        # Verify a replayed signed read fails its fresh nonce.
        saved = []
        def capture(raw):
            reply = transport(raw)
            saved.append(reply)
            return reply
        auth.transport = capture
        auth.read()
        auth.transport = lambda raw: saved[0]
        try:
            auth.read()
        except ValueError as exc:
            assert "response mismatch" in str(exc)
        else:
            raise AssertionError("replayed read accepted")
        print("PASS replay rejection", flush=True)
        auth.transport = transport
        bad = AuthorityClient(registry, receipt_pub, lambda raw: sign(artifact, raw), transport)
        try:
            bad.read()
        except ValueError as exc:
            assert "rejected request" in str(exc)
        else:
            raise AssertionError("substituted writer signature accepted")
        print("PASS writer signature substitution rejected", flush=True)
        os.write(stop_w, b"S")
        assert os.read(stopped_r, 1) == b"S"
        try:
            auth.read()
        except (ConnectionRefusedError, FileNotFoundError):
            print("PASS stopped authority fail-closed", flush=True)
        else:
            raise AssertionError("stopped authority accepted")
        os.close(drop_w)
        os._exit(0)
    os.close(drop_w)
    status = os.waitstatus_to_exitcode(os.waitpid(test, 0)[1])
    os.close(stop_w)
    server_status = os.waitstatus_to_exitcode(os.waitpid(server, 0)[1])
    shutil.rmtree(base)
    if status or server_status:
        raise RuntimeError(f"isolated fixture failed: client={status} authority={server_status}")
    print("PASS isolated UID boundary", flush=True)


if __name__ == "__main__":
    map_namespace()
    isolated()
