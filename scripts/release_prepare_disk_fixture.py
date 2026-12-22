"""Issue a local test policy from independently built candidate evidence.

This fixture cannot authorize production. Run only after auxiliary success.
"""
import json
from pathlib import Path
import shutil
import sys
import tempfile

from dependency_cache_sealing import inventory
from final_build_provenance import authorize, sha
from release_matrix_admission import ReleaseAdmission, go_view_digest, COMPANIONS
from source_provenance import canonical


def prepare(base, auxiliary, flavor):
    if flavor not in COMPANIONS: raise ValueError("flavor")
    roots=tuple(base/n for n in ("src","go","modules"))
    files={n:inventory(p) for n,p in zip(("src","go","modules"),roots)}
    dirs={n:sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir())
          for n,root in zip(("src","go","modules"),roots)}
    origins={n:sha(canonical(dict(view=n,files=files[n],directories=dirs[n]))) for n in files}
    views=canonical(dict(files=files,directories=dirs,origins=origins))
    source=(base/"source.json").read_bytes()
    with tempfile.TemporaryDirectory(dir=base) as cache:
        auth=authorize(object(),roots,source,views,json.loads(source)["head"],flavor,cache,
                       source_pin=sha(source),views_pin=sha(views))
    receipt=json.loads(auth.receipt)
    candidate=auxiliary/"aux-candidate"
    hashes=json.loads((candidate/"candidate.json").read_bytes())["files"]
    for name,h in hashes.items():
        if sha((candidate/name).read_bytes())!=h: raise ValueError("candidate digest")
    data=lambda n:(candidate/n).read_bytes()
    ui=(auxiliary/"ui.json").read_bytes() if flavor=="full" else None
    companion=data("cloudflared");manifest=data("cloudflared-manifest.json")
    record=data("cloudflared-provenance.json");closure=data("cloudflared-closure.json")
    metadata=data("cloudflared-metadata.txt")
    if manifest!=(base/"src"/COMPANIONS[flavor]).read_bytes(): raise ValueError("manifest target")
    policy=canonical(dict(schemaVersion=1,sourceSHA256=sha(source),head=receipt["head"],
        workflowSHA256=sha((base/"src/.github/workflows/release.yml").read_bytes()),
        platform="linux/arm64",flavor=flavor,goViewSHA256=go_view_digest(json.loads(views)),
        buildSHA256=receipt["buildSHA256"],closureSHA256=receipt["closureSHA256"],
        uiSHA256=sha(ui) if ui else None,companionSHA256=sha(companion),
        companionManifestSHA256=sha(manifest),companionRecordSHA256=sha(record)))
    pin=sha(policy)
    admission=ReleaseAdmission(policy,pin,ui,companion,manifest,record,closure,metadata)
    admission.check(auth,auth.generation,roots)
    names={"release-policy.json":policy,"cloudflared":companion,"cloudflared-manifest.json":manifest,
        "cloudflared-provenance.json":record,"cloudflared-closure.json":closure,
        "cloudflared-metadata.txt":metadata}
    if ui: names["ui.json"]=ui
    for name,raw in names.items(): (base/name).write_bytes(raw)
    target=base.parent/("app-input."+pin)
    base.rename(target)
    print("LOCAL FIXTURE POLICY",pin,flush=True)


if __name__=="__main__": prepare(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3])
