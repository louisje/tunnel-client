#!/usr/bin/env python3
"""L6.4d local acceptance using historical pinned actual artifacts and a new
actual same-flavor build. Test key, dirty host build, not production authority.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import sys

import archive_provenance as ap
import build_provenance as bp
import integrated_artifact_provenance as ip
import sbom_provenance as sp
from source_provenance import canonical, capture, verify_manifest

PUB = bytes.fromhex("43046bfe4092b3e94994eada15dcc20d8aaa07b658fd3954eb8e0efb8bdca5de")
A = Path("/tmp/tunnel-l64a.kTdgiyIi")
B = Path("/tmp/tunnel-l64b.e3UsxmYI")
C = Path("/tmp/tunnel-l64c.V9y5mfer")
F = Path("/tmp/tunnel-l64c-final.MoRb2NTs")
ROOT = Path(__file__).resolve().parent.parent


def check(ok, label):
    if not ok:
        raise AssertionError(label)
    print("PASS", label, flush=True)


def reject(call, reason, label):
    try:
        call()
    except ValueError as exc:
        check(reason in str(exc), label + " [" + str(exc) + "]")
    else:
        raise AssertionError("unexpected acceptance: " + label)


def manifest(root, name, pin):
    raw = (root/name).read_bytes()
    check(ap.digest(raw) == pin, root.name + "/" + name + " independent manifest")
    subprocess.run(["sha256sum", "-c", name], cwd=root, check=True)
    return {p.removeprefix("./"): h for h,p in (line.split("  ",1) for line in raw.decode().splitlines())}


def read_pinned(root, pins, name):
    raw = (root/name).read_bytes()
    check(ap.digest(raw) == pins[name], root.name + "/" + name + " snapshot")
    return raw


def historical(flavor, upstream, leaf):
    prefix = flavor+"/"
    a = {k: read_pinned(A,upstream,k) for k in (
        "source.json", flavor+".build.json", flavor, flavor+".signed-config.json", flavor+".artifact.json")}
    p = json.loads(read_pinned(C,leaf,prefix+"independent-pins.json"))
    raw = read_pinned(C,leaf,prefix+"artifact-record.json")
    check(raw == a[flavor+".artifact.json"], flavor + " upstream/downstream exact artifact record")
    r = ap.artifact_identity(raw,upstream[flavor+".artifact.json"])
    m = read_pinned(C,leaf,prefix+"archive-manifest.json")
    ar = json.loads(m)
    e = ip.Expectation(flavor=flavor, source_sha256=upstream["source.json"],
                       build_sha256=upstream[flavor+".build.json"], config_sha256=r["config_sha256"],
                       binary_sha256=upstream[flavor], challenge=ap.digest(("fixture "+flavor).encode()),
                       public_key=PUB, sbom_identity_sha256=leaf[prefix+"sbom-identity.json"], **p)
    i = ip.Inputs(a["source.json"],a[flavor+".build.json"],a[flavor],a[flavor+".signed-config.json"],raw,
                  read_pinned(C,leaf,prefix+ar["archiveName"]),read_pinned(C,leaf,prefix+"approved-inventory.json"),
                  m,read_pinned(C,leaf,prefix+p["sbom_name"]),read_pinned(C,leaf,prefix+"sbom-identity.json"))
    return e,i


def build_runtime(out, helper, signer):
    p=out/"alternate-runtime";p.mkdir()
    env0=json.loads(subprocess.check_output(["go","env","-json","GOROOT","GOCACHE","GOMODCACHE","GOOS","GOARCH"],cwd=ROOT))
    go=Path(env0["GOROOT"])/"bin/go"
    env=bp.build_environment(env0["GOOS"],env0["GOARCH"],env0["GOCACHE"],env0["GOMODCACHE"])
    source=canonical(capture(ROOT)); (p/"source.json").write_bytes(source)
    rec=bp.identity(ROOT,source,go,env,"runtime")
    build=canonical(rec); (p/"build.json").write_bytes(build)
    bp.verify_record(build,bp.identity(ROOT,source,go,env,"runtime"))
    head=json.loads(source)["head"]
    binary=p/"runtime"
    cmd=[str(go),"build",*bp.FLAGS,"-ldflags",bp.linker_flags(rec,head),"-o",str(binary),bp.TARGETS["runtime"]]
    (p/"command.json").write_bytes(canonical(dict(argv=cmd,environment=env)))
    subprocess.run(cmd,cwd=ROOT,env=env,check=True)
    metadata=subprocess.check_output([str(go),"version","-m",str(binary)],env=env,text=True)
    bp.verify_binary_metadata(rec,metadata); (p/"metadata").write_text(metadata)
    version=subprocess.check_output([str(binary),"--version"],env=env,text=True)
    bp.verify_version_output(rec,head,version); (p/"version").write_text(version)
    verify_manifest(source,capture(ROOT))
    nonce=ap.digest(b"L6.4d alternate actual runtime")
    subprocess.run([str(signer),str(p/"source.json"),str(p/"build.json"),str(binary),nonce,str(p)],check=True)
    raw=(p/"artifact-record.json").read_bytes(); r=json.loads(raw)
    stage=p/"stage"; stage.mkdir()
    shutil.copy2(binary,stage/ap.BINARIES["runtime"])
    for n in ("LICENSE","NOTICE"):
        shutil.copy2(ROOT/n,stage/n)
    stem=ap.BINARIES["runtime"]+"-v0.0.0-integrated-fixture-"+r["goos"]+"-"+r["goarch"]
    name=stem+".spdx.json"; report=stage/(stem+"-licenses.txt")
    subprocess.run([str(ROOT/"scripts/build_artifact_license_report.sh"),"--flavor","runtime","--goos",r["goos"],"--goarch",r["goarch"],"--output",str(report)],cwd=ROOT,check=True)
    sidecar=p/name
    subprocess.run([str(ROOT/"scripts/augment_sbom_files.sh"),"--input",str(C/"runtime/seed.spdx.json"),"--staged-dir",str(stage),"--output",str(sidecar)],cwd=ROOT,check=True)
    archive_path=p/(stem+".zip")
    inventory=ap.snapshot_inventory(stage,sidecar,"runtime",archive_path.name)
    subprocess.run([str(ROOT/"scripts/package_release_archive.sh"),"--flavor","runtime","--staged-dir",str(stage),"--sbom",str(sidecar),"--archive",str(archive_path)],cwd=ROOT,check=True)
    check(inventory==ap.snapshot_inventory(stage,sidecar,"runtime",archive_path.name),"alternate actual pre-package inventory unchanged")
    archive=archive_path.read_bytes(); sbom=sidecar.read_bytes()
    base=dict(archive_sha256=ap.digest(archive),artifact_sha256=ap.digest(raw),inventory_sha256=ap.digest(inventory))
    am=ap.capture(archive,raw,inventory,**base)
    kw=dict(base,archive_manifest_sha256=ap.digest(am),sbom_sha256=ap.digest(sbom),
            sbom_name=name,license_report_sha256=ap.digest(report.read_bytes()))
    sid=sp.capture(archive,raw,inventory,am,sbom,**kw)
    for n,v in (("approved-inventory.json",inventory),("archive-manifest.json",am),("sbom-identity.json",sid)):
        (p/n).write_bytes(v)
    e=ip.Expectation(flavor="runtime",source_sha256=ap.digest(source),build_sha256=ap.digest(build),
                     config_sha256=r["config_sha256"],binary_sha256=ap.digest(binary.read_bytes()),
                     challenge=nonce,public_key=PUB,sbom_identity_sha256=ap.digest(sid),**kw)
    i=ip.Inputs(source,build,binary.read_bytes(),(p/"signed-config.json").read_bytes(),raw,archive,inventory,am,sbom,sid)
    verify_manifest(source,capture(ROOT))
    check(True,"alternate actual source/build/metadata/version verified")
    return e,i


def save(out, name, e, record):
    (out/(name+".integrated.json")).write_bytes(record)
    d=dict(vars(e)); d["public_key"]=e.public_key.hex()
    (out/(name+".expectation.json")).write_bytes(canonical(d))


def cases(out, helper, signer, data):
    helper_pin=ap.digest(helper.read_bytes()) # local controlled fixture build only
    def v(e): return ip.Verifier(e,helper,helper_pin)
    records={}
    for f,(e,i) in data.items():
        raw=v(e).capture(i); records[f]=raw; save(out,f,e,raw)
        t=v(e)
        reject(lambda:t.verify(raw+b" ",ap.digest(raw+b" "),i),"mismatched integrated","noncanonical "+f)
        reject(lambda:t.verify(raw,"1"*64,i),"independent digest","wrong integrated record pin "+f)
        check(t.verify(raw,ap.digest(raw),i)==raw,f+" complete chain after failed attempts")
        reject(lambda:t.capture(i),"replay",f+" same exchange replay")
        for field in ("source","build","binary","artifact","archive","inventory","archive_manifest","sbom","sbom_identity"):
            x=replace(i,**{field:getattr(i,field)+b" "})
            reject(lambda:v(e).capture(x),"independent digest",f+" replaced "+field)
        reject(lambda:v(replace(e,license_report_sha256="1"*64)).capture(i),"license report pin mismatch",f+" license replacement")
        if f!="runtime":
            reject(lambda:v(replace(e,companion_binary_sha256="1"*64)).capture(i),"companion evidence pin mismatch",f+" companion replacement")
        for other,(oe,oi) in data.items():
            if f==other: continue
            reject(lambda:v(e).capture(oi),"independent digest",f+" complete cross-flavor "+other)
            # All downstream expectations and bytes remain valid; only signed
            # config crosses flavor. Go must reject, not a leaf hash check.
            reject(lambda:v(e).capture(replace(i,signed_config=oi.signed_config)),
                   "upstream artifact authority rejected",f+" signed cross-flavor "+other)
            reject(lambda:v(replace(e,flavor=other)).capture(i),
                   "companion expectation" if (f=="runtime" or other=="runtime") else "cross-layer",f+" expected flavor "+other)
    e,i=data["runtime"]
    alt_e,alt_i=build_runtime(out,helper,signer)
    check(alt_e.source_sha256!=e.source_sha256 and alt_e.build_sha256!=e.build_sha256,"actual same-flavor source/build identities differ")
    alt=v(alt_e).capture(alt_i); save(out,"alternate-runtime",alt_e,alt)
    check(alt!=records["runtime"],"actual alternate build integrated identity differs")
    for x,xi,y,yi,label in ((e,i,alt_e,alt_i,"old<-new"),(alt_e,alt_i,e,i,"new<-old")):
        reject(lambda:v(x).capture(yi),"independent digest",label+" full chain replay")
        reject(lambda:v(x).capture(replace(xi,signed_config=yi.signed_config)),"upstream artifact authority rejected",label+" same-flavor signed build replay")
        reject(lambda:v(x).capture(replace(xi,build=yi.build)),"independent digest",label+" same-flavor build replacement")
    reject(lambda:v(alt_e).verify(records["runtime"],ap.digest(records["runtime"]),alt_i),
           "mismatched integrated","old integrated record under new build")
    # A fresh challenge is signed by the existing runtimeconfig fixture collector.
    freshdir=out/"fresh-runtime";freshdir.mkdir()
    nonce=ap.digest(b"L6.4d fresh old runtime")
    subprocess.run([str(signer),str(A/"source.json"),str(A/"runtime.build.json"),str(A/"runtime"),nonce,str(freshdir)],check=True)
    check((freshdir/"artifact-record.json").read_bytes()==i.artifact,"fresh challenge stable artifact identity")
    fe=replace(e,challenge=nonce); fi=replace(i,signed_config=(freshdir/"signed-config.json").read_bytes())
    t=v(fe)
    reject(lambda:t.capture(i),"upstream artifact authority rejected","old challenge replay under new challenge")
    reject(lambda:t.capture(replace(fi,sbom=fi.sbom+b" ")),"independent digest","late leaf failure does not consume exchange")
    fresh=t.capture(fi);save(out,"fresh-runtime",fe,fresh)
    check(fresh!=records["runtime"],"fresh challenge distinct exchange")
    reject(lambda:v(fe).verify(records["runtime"],ap.digest(records["runtime"]),fi),"mismatched integrated","old exchange record under fresh challenge")
    reject(lambda:v(replace(fe,public_key=b"x"*32)).capture(fi),"upstream artifact authority rejected","wrong collector key")
    # Concurrent identical admissions must have exactly one winner.
    t=v(fe)
    def attempt():
        try: t.capture(fi); return "accepted"
        except ValueError as exc: return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes=list(pool.map(lambda _: attempt(),range(2)))
    check(sorted(outcomes)==["accepted","integrated exchange replay"],"concurrent single acceptance")


def main():
    if len(sys.argv)!=4: raise ValueError("usage: fixture <external output> <trusted verifier> <fixture signer>")
    out,helper,signer=map(lambda x:Path(x).resolve(strict=True),sys.argv[1:])
    if out.is_relative_to(ROOT) or any(out==p for p in (A,B,C,F)):
        raise ValueError("fresh independent evidence directory required")
    a=manifest(A,"SHA256SUMS","7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38")
    manifest(B,"SHA256SUMS","4a4807287fafe12c11da15d41c8f6ab44f6a97bf48656f65cacecade6d10be1f")
    c=manifest(C,"SHA256SUMS","0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42")
    manifest(C,"REGRESSION-SHA256SUMS","8a0268d9882411efe4e609977da37a40d3f0f450cf110855c656c891e4cfcd01")
    manifest(F,"SHA256SUMS","e436608dfdaeefb2af0e6b054bb8d4a06179de7ff037f832e4a77aca123acb3e")
    manifest(F,"FINAL-SHA256SUMS","8d44e5725ccc432c8a297ced0d19a8df7731059fbb8b909730f59f01726c05b0")
    cases(out,helper,signer,{f:historical(f,a,c) for f in ap.BINARIES})
    print("PASS integrated artifact authority acceptance",flush=True)


if __name__=="__main__":
    main()
