#!/usr/bin/env python3
"""Local L6.4c fixture: actual archives, leaf augmentation and license reports.

Uses L6.4b's real runtime binaries and explicit fixture cloudflared companion.
Seed SPDX is for file inventory only; no Syft package scan or release claim.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import archive_provenance as ap
import sbom_provenance as sp
from source_provenance import canonical


def check(ok,label):
    if not ok: raise ValueError(label)
    print("PASS",label,flush=True)


def reject(call,reason,label):
    try: call()
    except ValueError as exc: check(reason in str(exc),label)
    else: raise ValueError("unexpected acceptance: "+label)


def main():
    if len(sys.argv)!=4:
        raise ValueError("usage: sbom_identity_fixture.py <l64b evidence> <independent manifest digest> <output>")
    source=Path(sys.argv[1]).resolve(strict=True)
    out=Path(sys.argv[3]).resolve(strict=True)
    root=Path(__file__).resolve().parent.parent
    if out.is_relative_to(root) or out==source: raise ValueError("independent external evidence directory required")
    historical=(source/"SHA256SUMS").read_bytes()
    check(ap.digest(historical)==sys.argv[2],"historical L6.4b manifest pin")
    subprocess.run(["sha256sum","-c","SHA256SUMS"],cwd=source,check=True)
    pins={name.removeprefix("./"):digest for digest,name in (line.split("  ",1) for line in historical.decode().splitlines())}
    # Inspect the actual approved Cloudflared manifest through existing no-fetch
    # describe path. The old archive companion is an explicit fixture, not this
    # actual pinned distribution's executable.
    manifest=root/"pkg/cloudflared/manifest.json"
    runtime_manifest=root/"pkg/cloudflared/runtime/manifest.json"
    check(manifest.read_bytes()==runtime_manifest.read_bytes(),"checked-in companion manifest parity")
    shutil.copyfile(manifest,out/"checked-in-cloudflared-manifest.json")
    desc=subprocess.check_output([str(root/"scripts/build_cloudflared.sh"),"--goos","linux","--goarch","arm64","--describe"],cwd=root)
    (out/"cloudflared-describe.log").write_bytes(desc)
    check(b"go-module-proxy" in desc,"actual pinned companion describe without acquisition")
    for flavor, binary in ap.BINARIES.items():
        historical_dir=source/flavor
        prefix=flavor+"/"
        artifact=(historical_dir/"artifact-record.json").read_bytes()
        old_inventory=(historical_dir/"approved-inventory.json").read_bytes()
        old_manifest=(historical_dir/"archive-manifest.json").read_bytes()
        arpin=pins[prefix+"artifact-record.json"]
        ar=ap.artifact_identity(artifact,arpin)
        old_record=json.loads(old_manifest)
        old_archive=(historical_dir/old_record["archiveName"]).read_bytes()
        old_stem=old_record["archiveName"][:-4]
        old_name=old_stem+".spdx.json"
        old_sidecar=(historical_dir/old_name).read_bytes()
        oldrows={r["name"]:r for r in old_record["files"]}
        oldkw=dict(archive_sha256=pins[prefix+old_record["archiveName"]],
                   artifact_sha256=arpin,inventory_sha256=pins[prefix+"approved-inventory.json"],
                   archive_manifest_sha256=pins[prefix+"archive-manifest.json"],sbom_sha256=pins[prefix+old_name],
                   sbom_name=old_name,license_report_sha256=pins[prefix+"stage/"+old_stem+"-licenses.txt"])
        if flavor!="runtime":
            companion="cloudflared.exe" if ar["goos"]=="windows" else "cloudflared"
            oldkw.update(companion_binary_sha256=pins[prefix+"stage/"+companion],
                         companion_manifest_sha256=pins[prefix+"stage/cloudflared-manifest.json"])
        old_args=(old_archive,artifact,old_inventory,old_manifest,old_sidecar)
        old_id=sp.capture(*old_args,**oldkw)
        check(sp.verify(old_id,ap.digest(old_id),*old_args,**oldkw)==old_id,flavor+" historical archive SPDX binding")
        local=out/flavor;local.mkdir()
        stage=local/"stage";stage.mkdir()
        (local/"historical-sbom-identity.json").write_bytes(old_id)
        for path in (historical_dir/"stage").iterdir():
            if path.name.endswith("-licenses.txt"):continue
            dest=stage/path.name;shutil.copy2(path,dest)
        stem=binary+"-v0.0.0-sbom-fixture-"+ar["goos"]+"-"+ar["goarch"]
        report=stage/(stem+"-licenses.txt")
        legacy="client" if flavor=="full" else flavor
        license_cmd=[str(root/"scripts/build_artifact_license_report.sh"),"--flavor",legacy,"--goos",ar["goos"],"--goarch",ar["goarch"],"--output",str(report)]
        subprocess.run(license_cmd,cwd=root,check=True)
        # Same generation arguments, independently repeated output; existing
        # tool reads the checked-in base and companion reports.
        repeat=local/"license-repeat.txt"
        subprocess.run(license_cmd[:-1]+[str(repeat)],cwd=root,check=True)
        check(report.read_bytes()==repeat.read_bytes(),flavor+" existing license report deterministic")
        shutil.copyfile(root/"compliance"/f"oss-license-report-{legacy}.txt",local/"license-base-input.txt")
        if flavor!="runtime":
            shutil.copyfile(root/"compliance/oss-license-report-cloudflared-binary.txt",local/"license-companion-input.txt")
        seed=local/"seed.spdx.json";sidecar=local/(stem+".spdx.json")
        seed.write_bytes(canonical({"spdxVersion":"SPDX-2.3","dataLicense":"CC0-1.0","SPDXID":"SPDXRef-DOCUMENT",
                                   "name":binary,"documentNamespace":"https://example.invalid/local-sbom-identity-fixture/"+flavor,
                                   "creationInfo":{"created":"1980-01-01T00:00:00Z","creators":["Tool: sbom-identity-fixture"]},"files":[]}))
        augment=[str(root/"scripts/augment_sbom_files.sh"),"--input",str(seed),"--staged-dir",str(stage),"--output",str(sidecar)]
        subprocess.run(augment,cwd=root,check=True)
        repeat_sbom=local/"repeat.spdx.json"
        subprocess.run(augment[:-1]+[str(repeat_sbom)],cwd=root,check=True)
        check(sidecar.read_bytes()==repeat_sbom.read_bytes(),flavor+" existing SPDX augmentation deterministic")
        archive_path=local/(stem+".zip"); inventory=ap.snapshot_inventory(stage,sidecar,flavor,archive_path.name)
        (local/"approved-inventory.json").write_bytes(inventory)
        (local/"artifact-record.json").write_bytes(artifact)
        package=[str(root/"scripts/package_release_archive.sh"),"--flavor",legacy,"--staged-dir",str(stage),"--sbom",str(sidecar),"--archive",str(archive_path)]
        (local/"commands.json").write_bytes(canonical({"license":license_cmd,"augment":augment,"package":package}))
        subprocess.run(package,cwd=root,check=True)
        check(ap.snapshot_inventory(stage,sidecar,flavor,archive_path.name)==inventory,flavor+" pre-package inventory unchanged")
        archive=archive_path.read_bytes(); sbom=sidecar.read_bytes()
        base=dict(archive_sha256=ap.digest(archive),artifact_sha256=arpin,inventory_sha256=ap.digest(inventory))
        am=ap.capture(archive,artifact,inventory,**base);(local/"archive-manifest.json").write_bytes(am)
        kw=dict(base,archive_manifest_sha256=ap.digest(am),sbom_sha256=ap.digest(sbom),sbom_name=sidecar.name,
                license_report_sha256=ap.digest(report.read_bytes()))
        if flavor!="runtime":
            kw.update(companion_binary_sha256=oldkw["companion_binary_sha256"],
                      companion_manifest_sha256=oldkw["companion_manifest_sha256"])
        (local/"independent-pins.json").write_bytes(canonical(kw))
        args=(archive,artifact,inventory,am,sbom)
        result=sp.capture(*args,**kw);(local/"sbom-identity.json").write_bytes(result)
        check(sp.verify(result,ap.digest(result),*args,**kw)==result,flavor+" new archive SPDX identity")
        check(all("sha1" in r for r in json.loads(result)["files"]),flavor+" actual generated SHA1 and SHA256 inventory")
        reject(lambda:sp.capture(*args[:-1],old_sidecar,**dict(kw,sbom_sha256=ap.digest(old_sidecar))),
               "embedded/downloadable SPDX digest mismatch",flavor+" previously approved sidecar replacement")
        reject(lambda:sp.verify(old_id,ap.digest(old_id),*args,**kw),
               "mismatched SBOM identity",flavor+" old SBOM identity rejects new archive")
        reject(lambda:sp.capture(*args,**dict(kw,license_report_sha256="0"*64)),
               "license report pin mismatch",flavor+" license evidence replacement")
        if flavor!="runtime":
            reject(lambda:sp.capture(*args,**dict(kw,companion_manifest_sha256="0"*64)),
                   "companion evidence pin mismatch",flavor+" companion manifest pin replacement")
            reject(lambda:sp.capture(*args,**dict(kw,companion_binary_sha256="0"*64)),
                   "companion evidence pin mismatch",flavor+" companion binary pin replacement")
    print("PASS all actual SBOM identities",flush=True)


if __name__=="__main__":
    main()
