"""Run candidate auxiliary builds through a one-generation privileged supervisor.

The directory suffix is the externally supplied auxiliary plan pin. This
fixture produces candidate evidence only. Release approval is separate.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

from scratch_fd_transport import receive_directory
from scratch_supervisor import ConnectedProvider, peer_uid, socket_path


def worker(base, control, directory, nonce, uid):
    from release_auxiliary import build_auxiliary
    from build_scratch_reservation import ScratchReservation, SCRATCH, WORKSPACE, SEALED_INPUT
    from final_build_provenance import sha
    from source_provenance import canonical
    from toolchain_storage import Budget
    generation=object()
    pin=base.name.rsplit(".",1)[-1]
    plan=(base/"aux-plan.json").read_bytes()
    if sha(plan)!=pin: raise ValueError("auxiliary plan pin")
    spec=json.loads(plan)
    names=spec["viewSHA256"]
    allowed={"src","go","modules"} | ({"node","tools","store"} if spec["flavor"]=="full" else set())
    if set(names)!=allowed: raise ValueError("auxiliary view names")
    roots={n:base/n for n in names}
    receipts={n:(base/"receipts"/(n+".json")).read_bytes() for n in names}
    if any(sha(receipts[n])!=names[n] for n in names): raise ValueError("auxiliary view pins")
    provider=ConnectedProvider(uid,generation,nonce,control,directory)
    reservation=ScratchReservation(Budget(SCRATCH),generation)
    scratch=provider.create(generation)
    mount=base/"aux-mount";mount.mkdir()
    try:
        scratch.open()
        result=build_auxiliary(base/"checkout",(base/"source.json").read_bytes(),plan,pin,
            roots,receipts,mount,base/"aux-work",zip_proof=(base/"cloud-zip-proof.json").read_bytes(),scratch=scratch.fd,
            sealed_budget=Budget(SEALED_INPUT),workspace_budget=Budget(WORKSPACE))
    finally:
        scratch.close()
        reservation.release_after_cleanup(unmounted=True,disposed=True)
        mount.rmdir()
    out=base/"aux-candidate";out.mkdir()
    names={"ui":"ui.json","companion":"cloudflared","companionRecord":"cloudflared-provenance.json",
           "companionManifest":"cloudflared-manifest.json","cloudClosure":"cloudflared-closure.json",
           "cloudMetadata":"cloudflared-metadata.txt"}
    sums={}
    for key,data in result.items():
        if data is None: continue
        name=names[key]
        with (out/name).open("xb") as f: f.write(data)
        sums[name]=sha(data)
    (out/"candidate.json").write_bytes(canonical(dict(schemaVersion=1,planSHA256=pin,files=sums)))
    print("CANDIDATE",out,flush=True)


def connected(base, control, nonce, uid):
    conn=socket.socket(fileno=control)
    if peer_uid(conn)!=0: raise PermissionError("root supervisor required")
    fd=receive_directory(conn,nonce,0)
    try:
        proc=subprocess.Popen(["unshare","--user","--map-root-user","--mount","--propagation",
            "private",sys.executable,str(Path(__file__).resolve()),"--worker",str(base),
            str(conn.fileno()),str(fd),nonce.hex(),str(uid)],pass_fds=(conn.fileno(),fd))
    finally:
        os.close(fd);conn.close()
    return proc.wait()


def main(base, nonce, pin):
    from final_build_provenance import sha
    if sha((base/"aux-plan.json").read_bytes())!=pin or base.name.rsplit(".",1)[-1]!=pin:
        raise ValueError("independent auxiliary plan pin")
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as conn:
        conn.connect(str(socket_path(os.getuid(),nonce)/"control"))
        if peer_uid(conn)!=0: raise PermissionError("root supervisor required")
        conn.sendall(json.dumps(dict(generation=nonce.hex(),script=str(Path(__file__).resolve()),
            base=str(base),python=sys.executable)).encode())
        reply=json.loads(conn.recv(65536))
        print(reply["output"],end="",flush=True)
        return reply["status"]


if __name__=="__main__":
    if sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4]),bytes.fromhex(sys.argv[5]),int(sys.argv[6]))
    elif sys.argv[1]=="--connected":
        sys.exit(connected(Path(sys.argv[2]),int(sys.argv[3]),bytes.fromhex(sys.argv[4]),int(sys.argv[5])))
    else:
        sys.exit(main(Path(sys.argv[1]).resolve(strict=True),bytes.fromhex(sys.argv[2]),sys.argv[3]))
