"""Local clean-source policy issuer fixture. Never grants production approval.

Run against a fresh local Git checkout and pre-staged Go and module views.
The printed policy pin is passed explicitly to the disk fixture.
"""
import json
import os
from pathlib import Path
import shutil
import sys

from dependency_cache_sealing import inventory
from final_build_provenance import authorize, sha
from immutable_inputs import stage_source
from release_matrix_admission import admit_source, go_view_digest, WORKFLOW
from source_provenance import canonical, capture


def prepare(base, target="linux/arm64"):
    from release_platform import Target
    target=Target(target).platform
    base=Path(base).resolve(strict=True)
    checkout=base/"checkout"
    source=canonical(capture(checkout,release=True))
    stage_source(checkout,base/"src",json.loads(source))
    (base/"source.json").write_bytes(source)
    roots=tuple(base/n for n in ("src","go","modules"))
    files={n:inventory(p) for n,p in zip(("src","go","modules"),roots)}
    dirs={n:sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir())
          for n,root in zip(("src","go","modules"),roots)}
    origins={n:sha(canonical(dict(view=n,files=files[n],directories=dirs[n]))) for n in files}
    views=canonical(dict(files=files,directories=dirs,origins=origins))
    cache=base/"policy-cache";cache.mkdir()
    try:
        auth=authorize(object(),roots,source,views,json.loads(source)["head"],"runtime",cache,
                       source_pin=sha(source),views_pin=sha(views),target=target)
    finally:
        shutil.rmtree(cache)
    receipt=json.loads(auth.receipt)
    policy=canonical(dict(schemaVersion=1,sourceSHA256=sha(source),head=receipt["head"],
        workflowSHA256=sha((checkout/WORKFLOW).read_bytes()),platform=target,flavor="runtime",
        goViewSHA256=go_view_digest(json.loads(views)),buildSHA256=receipt["buildSHA256"],
        closureSHA256=receipt["closureSHA256"],uiSHA256=None,companionSHA256=None,
        companionManifestSHA256=None,companionRecordSHA256=None))
    pin=sha(policy)
    admit_source(checkout,source,policy,pin)
    (base/"release-policy.json").write_bytes(policy)
    (base/"policy-pin").write_text(pin+"\n")
    print("LOCAL_FIXTURE_POLICY_PIN",pin,flush=True)


if __name__=="__main__": prepare(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else "linux/arm64")
