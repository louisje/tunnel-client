"""Prepare local fixture views from separately verified downloads. No release approval."""
import json
from pathlib import Path
import shutil
import sqlite3
import sys

from final_build_provenance import sha
from immutable_inputs import stage_source
from node_provenance import capture as node_capture
from release_auxiliary import view_receipt
from source_provenance import canonical


def main(d):
    d=Path(d).resolve(strict=True)
    stage=d/"input";stage.mkdir()
    shutil.move(str(d/"checkout"),stage/"checkout")
    source=(d/"source.json").read_bytes()
    (stage/"source.json").write_bytes(source)
    stage_source(stage/"checkout",stage/"src",json.loads(source))
    goroot=Path("/tmp/tunnel-l625d-current.wXjyUZsh/go")
    shutil.copytree(goroot,stage/"go",copy_function=shutil.copyfile)
    for p in (stage/"go").rglob("*"):
        if p.is_file(): p.chmod((goroot/p.relative_to(stage/"go")).stat().st_mode & 0o777)
    shutil.copytree(d/"cloud-modules",stage/"modules",copy_function=shutil.copyfile)
    for p in (stage/"modules/cache/download").rglob("*.zip"): p.unlink()
    node=stage/"node";(node/"bin").mkdir(parents=True);(node/"lib").mkdir()
    record=node_capture(d/"node-dist/bin/node","22.23.3")
    assert record["pinMatches"]
    shutil.copyfile(d/"node-dist/bin/node",node/"bin/node");(node/"bin/node").chmod(0o555)
    for name,entry in record["libraries"].items():
        dest=node/"lib"/name
        shutil.copyfile(entry["file"]["resolved"],dest)
        dest.chmod(0o555 if name.startswith("ld-linux-") else 0o444)
    tools=stage/"tools";tools.mkdir()
    shutil.copyfile(d/"pnpm-dist/pnpm-native",tools/"pnpm-native");(tools/"pnpm-native").chmod(0o555)
    shutil.copyfile(d/"esbuild.bin",tools/"esbuild");(tools/"esbuild").chmod(0o555)
    shutil.copyfile(d/"rollup.node",tools/"rollup.node")
    cache=d/"xdg-cache/pnpm"
    if cache.is_dir(): shutil.copytree(cache,tools/"metadata")
    store=stage/"store/v11";store.mkdir(parents=True)
    shutil.copytree(d/"pnpm-store/v11/files",store/"files",copy_function=shutil.copyfile)
    with sqlite3.connect(d/"pnpm-store/v11/index.db") as src, sqlite3.connect(store/"index.db") as dst:
        src.backup(dst)
    proof=(d/"cloud-proof/cloud-zip-proof.json").read_bytes()
    (stage/"cloud-zip-proof.json").write_bytes(proof)
    receipts=stage/"receipts";receipts.mkdir()
    names=("src","go","modules","node","tools","store")
    raws={n:view_receipt(stage/n) for n in names}
    for n,raw in raws.items(): (receipts/(n+".json")).write_bytes(raw)
    go=json.loads(raws["go"])
    origin=sha(canonical(dict(view="go",files=go["files"],directories=go["directories"])))
    goview=sha(canonical(dict(files=go["files"],directories=go["directories"],origin=origin)))
    proof_data=json.loads(proof)
    plan=canonical(dict(schemaVersion=1,sourceSHA256=sha(source),head=json.loads(source)["head"],
        platform="linux/arm64",flavor="full",viewSHA256={n:sha(raws[n]) for n in names},
        goViewSHA256=goview,esbuildSHA256=sha((tools/"esbuild").read_bytes()),
        cloudClosureSHA256=proof_data["closureSHA256"],cloudZipProofSHA256=sha(proof)))
    (stage/"aux-plan.json").write_bytes(plan)
    pin=sha(plan)
    final=d/("input."+pin);stage.rename(final)
    (d/"input-path").write_text(str(final)+"\n")
    (d/"plan-pin").write_text(pin+"\n")
    (d/"node-startup.json").write_bytes(canonical(record))
    print("LOCAL FIXTURE PLAN",pin,flush=True)


if __name__=="__main__": main(sys.argv[1])
