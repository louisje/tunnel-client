"""L6.5 local regressions for fully re-pinned ambiguity and helper TOCTOU.

Uses existing real L6.4a/c evidence and local fixture signer. Historical
implementation is executed only to demonstrate the prior bounded gaps.
"""
import copy
from dataclasses import replace
import importlib.util
import json
import os
from pathlib import Path
import pickle
import shutil
import subprocess
import sys
from unittest.mock import patch

import archive_provenance as ap
import integrated_artifact_provenance as ip
import sbom_provenance as sp
from integrated_artifact_fixture import A, C, check, historical, manifest, reject, save
from source_provenance import canonical

D=Path("/tmp/tunnel-l64d.HrWkmj66")


def prior_module(pins):
    name="historical_integrated_artifact_provenance"
    path=D/"sources/scripts/integrated_artifact_provenance.py"
    check(ap.digest(path.read_bytes())==pins["sources/scripts/integrated_artifact_provenance.py"],"historical verifier source pin")
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec)
    sys.modules[name]=m
    spec.loader.exec_module(m)
    return m


def old_verifier(old,e,helper):
    return old.Verifier(old.Expectation(**vars(e)),helper)


def previous_input(old,i):
    return old.Inputs(**vars(i))


def rebind(out,e,i,source,build,signer):
    out.mkdir()
    (out/"source.json").write_bytes(source)
    (out/"build.json").write_bytes(build)
    # The actual historical runtime binary is not modified or executed.
    subprocess.run([str(signer),str(out/"source.json"),str(out/"build.json"),str(A/"runtime"),
                    e.challenge,str(out)],check=True)
    raw=(out/"artifact-record.json").read_bytes()
    base=dict(archive_sha256=e.archive_sha256,artifact_sha256=ap.digest(raw),inventory_sha256=e.inventory_sha256)
    am=ap.capture(i.archive,raw,i.inventory,**base)
    kw={**e.leaf_pins(),**base,"archive_manifest_sha256":ap.digest(am)}
    sid=sp.capture(i.archive,raw,i.inventory,am,i.sbom,**kw)
    (out/"archive-manifest.json").write_bytes(am)
    (out/"sbom-identity.json").write_bytes(sid)
    ne=replace(e,source_sha256=ap.digest(source),build_sha256=ap.digest(build),
               artifact_sha256=ap.digest(raw),archive_manifest_sha256=ap.digest(am),
               sbom_identity_sha256=ap.digest(sid))
    ni=replace(i,source=source,build=build,artifact=raw,archive_manifest=am,sbom_identity=sid,
               signed_config=(out/"signed-config.json").read_bytes())
    return ne,ni


def semantic_cases(out,e,i,helper,pin,signer,old):
    valid=ip.Verifier(e,helper,pin).capture(i)
    save(out,"valid",e,valid)
    # Ordinary JSON decoding of duplicate-key mutations is identical; all
    # candidate pins, signed binding, artifact and leaf records are regenerated.
    duplicate_source=i.source.replace(b'"dirty": true',b'"dirty": false, "dirty": true',1)
    check(duplicate_source!=i.source and json.loads(duplicate_source)==json.loads(i.source),"duplicate source control")
    dup_build=i.build.replace(b'"GOFLAGS": ""',b'"GOFLAGS":"bad","GOFLAGS":""',1)
    check(dup_build!=i.build and json.loads(dup_build)==json.loads(i.build),"duplicate build control")
    def source_build(s):
        b=json.loads(i.build);b["sourceSHA256"]=ap.digest(s);return canonical(b)
    null=json.loads(i.build);null["effective"]["GOFLAGS"]=None
    extra=json.loads(i.build);extra["effective"]["UNAPPROVED_FIXTURE_ENV"]="fixture-secret-sentinel"
    lock=json.loads(i.build);lock["locks"]["go.mod"]="1"*64
    dirty=json.loads(i.source);dirty["dirty"]=False
    missing=json.loads(i.source);missing["files"]=[r for r in missing["files"] if r["path"]!="go.sum"]
    excluded=json.loads(i.source);excluded["excludedUntracked"]=["go.mod"]
    cases={
        "duplicate-source":(duplicate_source,source_build(duplicate_source),"duplicate JSON key"),
        "duplicate-build":(i.source,dup_build,"duplicate JSON key"),
        "noncanonical-build":(i.source,i.build+b" ","noncanonical"),
        "null-effective":(i.source,canonical(null),"invalid source/build evidence authority"),
        "unapproved-env":(i.source,canonical(extra),"unexpected build environment evidence"),
        "lock-mismatch":(i.source,canonical(lock),"source/build lock authority mismatch"),
        "missing-source-lock":(canonical(missing),source_build(canonical(missing)),"source/build lock authority mismatch"),
        "dirty-state-forgery":(canonical(dirty),source_build(canonical(dirty)),"source dirty-state or exclusion mismatch"),
        "contradictory-exclusion":(canonical(excluded),source_build(canonical(excluded)),"source dirty-state or exclusion mismatch"),
    }
    for name,(source,build,reason) in cases.items():
        p=out/name
        ne,ni=rebind(p,e,i,source,build,signer)
        # Prove prior path actually admitted this complete synthetic authority;
        # the local fixture key is not an externally approved signing identity.
        before=old_verifier(old,ne,D/"verify-helper").capture(previous_input(old,ni))
        save(p,"historical-accepted",ne,before)
        check(b"fixture-secret-sentinel" not in before,name+" historical record redaction")
        check(True,name+" prior accepted fully repinned candidate")
        reject(lambda:ip.Verifier(ne,helper,pin).capture(ni),reason,name+" hardened rejection")
    # Existing L6.1 semantic gate is still caller-owned; make its independent
    # reconstructed inventory mismatch explicit rather than claim full trust.
    from source_provenance import verify_manifest
    reject(lambda:verify_manifest(canonical(dirty),json.loads(i.source)),
           "mismatched source manifest","dirty state forgery independent reconstruction")


def helper_cases(out,e,i,helper,pin,old):
    p=out/"helper-boundary";p.mkdir()
    candidate=p/"helper";shutil.copy2(helper,candidate)
    valid_record=p/"artifact.json";valid_record.write_bytes(i.artifact)
    # Controlled fixture impostor ignores input and returns the actual artifact
    # record. No production executable is modified.
    impostor=p/"impostor"
    impostor.write_text("#!/bin/sh\ncat >/dev/null\ncat '"+str(valid_record)+"'\n")
    impostor.chmod(0o700)
    bad=replace(i,signed_config=i.signed_config+b" ")
    prior=old_verifier(old,e,candidate)
    current=ip.Verifier(e,candidate,pin)
    os.replace(impostor,candidate)
    check(bool(prior.capture(previous_input(old,bad))),"prior mutable helper path accepted invalid signed evidence")
    reject(lambda:ip.Verifier(e,candidate,pin),"independent digest mismatch","replaced helper before snapshot")
    reject(lambda:current.capture(bad),"upstream artifact authority rejected","pathname replacement after snapshot cannot bypass signature")
    check(bool(current.capture(i)),"same exchange valid after helper replacement failure")
    reject(lambda:current.capture(i),"replay","sealed helper replay")
    candidate.unlink();shutil.copy2(helper,candidate)
    current=ip.Verifier(e,candidate,pin)
    with candidate.open("wb") as f: f.write(b"changed in place")
    reject(lambda:current.capture(bad),"upstream artifact authority rejected","in-place mutation after snapshot cannot bypass signature")
    check(bool(current.capture(i)),"in-place mutation does not change trusted snapshot")
    link=p/"link";link.symlink_to(helper)
    reject(lambda:ip.Verifier(e,link,pin),"snapshot unavailable","helper symlink rejected")
    fifo=p/"fifo";os.mkfifo(fifo)
    reject(lambda:ip.Verifier(e,fifo,pin),"type or size","helper FIFO nonblocking rejection")
    fifo.unlink()
    reject(lambda:ip.Verifier(e,p/"missing",pin),"snapshot unavailable","helper missing")
    reject(lambda:ip.Verifier(e,helper,"1"*64),"independent digest","wrong helper pin")
    current=ip.Verifier(e,helper,pin)
    for name,call in (("copy",lambda:copy.copy(current)),("deepcopy",lambda:copy.deepcopy(current)),("pickle",lambda:pickle.dumps(current))):
        try: call()
        except TypeError: check(True,name+" exchange rejection")
        else: raise AssertionError(name+" accepted")
    with patch("os.memfd_create",side_effect=OSError("fixture seal unavailable")):
        reject(lambda:current.capture(i),"sealed upstream verifier unavailable","sealed execution unavailable fail closed")
    check(bool(current.capture(i)),"sealed execution failure does not consume exchange")


def main():
    if len(sys.argv)!=5: raise ValueError("usage: fixture output helper helper-pin signer")
    out=Path(sys.argv[1]).resolve(strict=True);helper=Path(sys.argv[2]).resolve(strict=True)
    pin=sys.argv[3];signer=Path(sys.argv[4]).resolve(strict=True)
    a=manifest(A,"SHA256SUMS","7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38")
    c=manifest(C,"SHA256SUMS","0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42")
    d=manifest(D,"SHA256SUMS","f503cedfb1b77201988c2fb8f537fb984d96de1987cffb6962b66db287301e6f")
    old=prior_module(d)
    e,i=historical("runtime",a,c)
    semantic_cases(out,e,i,helper,pin,signer,old)
    helper_cases(out,e,i,helper,pin,old)
    print("PASS L6.5 negative authority acceptance",flush=True)


if __name__=="__main__":
    main()
