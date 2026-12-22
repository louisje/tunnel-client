"""Native sealed UI toolchain rejection fixture; never issues release authority."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from release_auxiliary import sealed_views, view_receipt, ui_build
from final_build_provenance import sha
from toolchain_storage import Budget


def worker(base, repo, node_stage):
    roots={n:base/n for n in ("src","node")}
    roots["src"].mkdir()
    shutil.copyfile(repo/"package.json",roots["src"]/"package.json")
    roots["node"].mkdir()
    for n in ("bin","lib"):
        shutil.copytree(node_stage/n,roots["node"]/n,copy_function=shutil.copyfile)
    for p in (roots["node"]/"bin/node", roots["node"]/"lib/ld-linux-aarch64.so.1"):
        p.chmod(0o555)
    receipts={n:view_receipt(p) for n,p in roots.items()}
    pins={n:sha(v) for n,v in receipts.items()}
    sealed=Budget(480*1024**2); workspace=Budget(256*1024**2)
    mount=base/"mount";mount.mkdir()
    with sealed_views(roots,receipts,pins,mount,sealed) as views:
        original=(views/"src/package.json").read_bytes()
        (roots["src"]/"package.json").write_bytes(b'{}')
        assert (views/"src/package.json").read_bytes()==original
        try:
            ui_build(views,base/"workspace",workspace,esbuild_sha="0"*64)
        except ValueError as exc:
            if not str(exc).startswith("Node version mismatch:"): raise
            print("PASS sealed source unchanged after host mutation",flush=True)
            print("PASS actual Node rejected:",exc,flush=True)
        else:
            raise AssertionError("fixture expected mismatched Node")
    assert sealed.used==0 and workspace.used==0
    print("PASS sealed and workspace reservations released",flush=True)


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--worker":
        worker(*map(Path,sys.argv[2:]))
    else:
        with tempfile.TemporaryDirectory(prefix="tunnel-release-aux-fixture.") as d:
            subprocess.run(["unshare","--user","--map-root-user","--mount","--propagation",
                "private",sys.executable,str(Path(__file__).resolve()),"--worker",d,
                str(Path(__file__).resolve().parent.parent),
                "/tmp/tunnel-l62d3b-sealed.XYU7MYPN/stage"],check=True)
