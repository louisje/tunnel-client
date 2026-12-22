"""Exercise a root supervisor and an independently namespaced build worker."""
import os
import json
import socket
import subprocess
import sys
from pathlib import Path
from scratch_fd_transport import receive_directory
from scratch_supervisor import ConnectedProvider, peer_uid, socket_path


def worker(base, control, directory, nonce, uid):
    import build_offline_fixture
    def provider(generation):
        return ConnectedProvider(uid, generation, nonce, control, directory)
    from release_matrix_admission import ReleaseAdmission
    # The directory suffix carries the independently supplied fixture pin.
    policy=(base / "release-policy.json").read_bytes()
    from release_matrix_admission import load_policy
    pin=base.name.rsplit(".",1)[-1]
    flavor=load_policy(policy,pin)["flavor"]
    def optional(name):
        p=base/name
        return p.read_bytes() if p.exists() else None
    admission=ReleaseAdmission(policy,pin,optional("ui.json"),optional("cloudflared"),
        optional("cloudflared-manifest.json"),optional("cloudflared-provenance.json"),
        optional("cloudflared-closure.json"),optional("cloudflared-metadata.txt"))
    build_offline_fixture.main(base, base / "go/bin/go", provider_factory=provider,
                               release_admission=admission, source_root=base / "checkout",flavor=flavor)


def connected(base, control, nonce, uid):
    conn = socket.socket(fileno=control)
    if peer_uid(conn) != 0:
        raise PermissionError("root supervisor required")
    fd = receive_directory(conn, nonce, 0)
    try:
        args = ["unshare", "--user", "--map-root-user", "--mount", "--propagation",
                "private", sys.executable, str(Path(__file__).resolve()), "--worker",
                str(base), str(conn.fileno()), str(fd), nonce.hex(), str(uid)]
        proc = subprocess.Popen(args, pass_fds=(conn.fileno(), fd))
    finally:
        os.close(fd)
        conn.close()
    return proc.wait()


def main(base, uid, nonce):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
        conn.connect(str(socket_path(uid, nonce) / "control"))
        if peer_uid(conn) != 0:
            raise PermissionError("root supervisor required")
        request = dict(generation=nonce.hex(), script=str(Path(__file__).resolve()), base=str(base), python=sys.executable)
        conn.sendall(json.dumps(request).encode())
        reply = json.loads(conn.recv(65536))
        print(reply["output"], end="", flush=True)
        return reply["status"]


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]),
               bytes.fromhex(sys.argv[5]), int(sys.argv[6]))
    elif sys.argv[1] == "--connected":
        sys.exit(connected(Path(sys.argv[2]), int(sys.argv[3]),
                           bytes.fromhex(sys.argv[4]), int(sys.argv[5])))
    else:
        from release_matrix_admission import load_policy
        base = Path(sys.argv[1]).resolve(strict=True)
        pin = sys.argv[3]
        load_policy((base / "release-policy.json").read_bytes(), pin)
        if base.name.rsplit(".", 1)[-1] != pin:
            raise ValueError("fixture directory pin mismatch")
        sys.exit(main(base, os.getuid(), bytes.fromhex(sys.argv[2])))
