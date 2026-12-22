"""Build and verify a local UI candidate without privileged scratch."""
import json
from pathlib import Path
import subprocess
import sys

from final_build_provenance import sha, decode, source_binding
from release_auxiliary import sealed_views, ui_build
from source_provenance import canonical, capture
from toolchain_storage import Budget
import adminui_provenance as ui


def worker(base,pin):
    plan_raw=(base/"aux-plan.json").read_bytes()
    if sha(plan_raw)!=pin: raise ValueError("plan pin")
    plan=decode(plan_raw)
    if plan["flavor"]!="full": raise ValueError("full plan required")
    source=(base/"source.json").read_bytes()
    if sha(source)!=plan["sourceSHA256"] or canonical(capture(base/"checkout",release=True))!=source:
        raise ValueError("source pin")
    names=("src","node","tools","store")
    roots={n:base/n for n in names}
    receipts={n:(base/"receipts"/(n+".json")).read_bytes() for n in names}
    pins={n:plan["viewSHA256"][n] for n in names}
    source_binding(source,decode(receipts["src"])["files"],plan["head"])
    mount=base/"ui-mount";mount.mkdir()
    try:
        with sealed_views(roots,receipts,pins,mount,Budget(480*1024**2)) as views:
            assets,tool=ui_build(views,base/"ui-work",Budget(256*1024**2),
                                esbuild_sha=plan["esbuildSHA256"])
            tool["sealedViewsSHA256"]=sha(canonical(pins))
            record=canonical(ui.asset_manifest(views/"src/pkg/adminui/assets",source,
                ui.source_inputs(views/"src",source),tool))
    finally: mount.rmdir()
    with (base/"ui.json").open("xb") as f: f.write(record)
    print("UI candidate SHA256",sha(record),flush=True)


if __name__=="__main__":
    if sys.argv[1]=="--worker": worker(Path(sys.argv[2]),sys.argv[3])
    else:
        subprocess.run(["unshare","--user","--map-root-user","--mount","--propagation","private",
            sys.executable,str(Path(__file__).resolve()),"--worker",sys.argv[1],sys.argv[2]],check=True)
