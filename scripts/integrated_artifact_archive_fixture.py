"""Actual L6.4b -> L6.4c archive-only replacement under stable upstream identity."""
from dataclasses import replace
import json
from pathlib import Path
import sys

import archive_provenance as ap
import integrated_artifact_provenance as ip
from integrated_artifact_fixture import A, B, C, check, historical, manifest, read_pinned, reject, save


def main():
    if len(sys.argv)!=3: raise ValueError("usage: archive fixture <output> <trusted helper>")
    out, helper = map(lambda s:Path(s).resolve(strict=True),sys.argv[1:])
    helper_pin=ap.digest(helper.read_bytes()) # local controlled fixture build only
    a=manifest(A,"SHA256SUMS","7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38")
    b=manifest(B,"SHA256SUMS","4a4807287fafe12c11da15d41c8f6ab44f6a97bf48656f65cacecade6d10be1f")
    c=manifest(C,"SHA256SUMS","0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42")
    for f in ap.BINARIES:
        prefix=f+"/"
        e,i=historical(f,a,c)
        am=read_pinned(B,b,prefix+"archive-manifest.json"); ar=json.loads(am)
        stem=ar["archiveName"][:-4]; name=stem+".spdx.json"
        sid=read_pinned(C,c,prefix+"historical-sbom-identity.json")
        old_e=replace(e,archive_sha256=b[prefix+ar["archiveName"]],
                      inventory_sha256=b[prefix+"approved-inventory.json"],
                      archive_manifest_sha256=b[prefix+"archive-manifest.json"],
                      sbom_sha256=b[prefix+name],sbom_name=name,
                      sbom_identity_sha256=c[prefix+"historical-sbom-identity.json"],
                      license_report_sha256=b[prefix+"stage/"+stem+"-licenses.txt"])
        old_i=replace(i,archive=read_pinned(B,b,prefix+ar["archiveName"]),
                      inventory=read_pinned(B,b,prefix+"approved-inventory.json"),
                      archive_manifest=am,sbom=read_pinned(B,b,prefix+name),sbom_identity=sid)
        check(read_pinned(B,b,prefix+"artifact-record.json")==i.artifact,f+" historical same artifact")
        # Fixture deliberately repeats the SAME recorded challenge in isolated
        # verifier lifetimes to test only leaf binding. Real callers must not.
        v=lambda ex:ip.Verifier(ex,helper,helper_pin)
        old=v(old_e).capture(old_i); new=v(e).capture(i)
        save(out,f+"-old-archive",old_e,old)
        save(out,f+"-new-archive",e,new)
        check(old!=new,f+" archive-only identity differs")
        for x,xi,yi,label in ((e,i,old_i,"new<-old"),(old_e,old_i,i,"old<-new")):
            reject(lambda:v(x).capture(yi),"independent digest",f+" "+label+" actual complete leaf replacement")
            reject(lambda:v(x).capture(replace(xi,sbom=yi.sbom)),"independent digest",f+" "+label+" actual downloadable SBOM replacement")
        reject(lambda:v(e).verify(old,ap.digest(old),i),"mismatched integrated",f+" old exchange record with new archive")
        reject(lambda:v(old_e).verify(new,ap.digest(new),old_i),"mismatched integrated",f+" new exchange record with old archive")
    print("PASS actual archive-only replacement acceptance",flush=True)


if __name__=="__main__":
    main()
