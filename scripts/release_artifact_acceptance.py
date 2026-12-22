"""Local-only artifact assembly and L6.3–L6.5 exchange for disk receipts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import archive_provenance as ap
import sbom_provenance as sp
import integrated_artifact_provenance as ip
import external_artifact_authority as ea
from authority_lifecycle import CheckpointLedger, snapshot
from authority_checkpoint_store import CheckpointStore
from authority_key_generation import KeyGeneration
from release_artifact_integration import admit, read, pinned_read
from source_provenance import canonical

HELPER = Path("/tmp/tunnel-l65c-final.ZATCE60w/helper")
SIGNER = HELPER.with_name("signer")
HELPER_PIN = "7dd55f845870b90b0a20560c209c844494166fedb5658176dbd54068aac56a4b"
SIGNER_PIN = "86b46202c0f3c0e9a019188606f7d986f7849bdbc2bec09c8d7f5a3572ba8102"
PUB = bytes.fromhex("43046bfe4092b3e94994eada15dcc20d8aaa07b658fd3954eb8e0efb8bdca5de")


def run(args, **kwargs):
    subprocess.run(list(map(str,args)), check=True, **kwargs)


def package_inventory(receipt, package, source_root, source):
    """Module inventory from admitted Go closures and the pinned UI lock.

    UI entries include development/optional packages in the frozen lock.
    License assertions remain NOASSERTION unless independently established.
    """
    modules = {}
    def add(name, version, evidence):
        key = (name, version)
        modules.setdefault(key, set()).add(evidence)
    add("github.com/openai/tunnel-client", source["head"], "client-source")
    add("Go standard library", receipt["build"]["toolchain"]["version"], "go-toolchain")
    for module in receipt["closure"]["modules"].values():
        add(module["Path"], module.get("Version", "source"), "client-go-closure")
    if "cloudflared-closure.json" in package:
        manifest=json.loads(package["cloudflared-manifest.json"])
        add(manifest["module_path"],manifest["module_version"],"cloudflared-source")
        closure=json.loads(package["cloudflared-closure.json"])
        for key,module in closure["modules"].items():
            replacement=closure["replacements"].get(key)
            if replacement:
                name,version=replacement.rsplit("@",1)
            else:
                name,version=module["Path"],module.get("Version","source")
            add(name,version,"cloudflared-go-closure")
    if receipt["flavor"] == "full":
        import yaml
        lock=read(source_root/"adminui/pnpm-lock.yaml")
        entries={r["path"]:r["sha256"] for r in source["files"]}
        if ap.digest(lock)!=entries["adminui/pnpm-lock.yaml"]:
            raise ValueError("UI lock source mismatch")
        document=yaml.safe_load(lock)
        for key in document.get("packages",{}):
            name,version=key.rsplit("@",1)
            add(name,version,"ui-frozen-lock-including-build-dependencies")
    rows=[]
    for (name,version), origins in sorted(modules.items()):
        ident=ap.digest((name+"@"+version).encode())[:24]
        rows.append(dict(SPDXID="SPDXRef-Package-"+ident,name=name,versionInfo=version,
            downloadLocation="NOASSERTION",filesAnalyzed=False,licenseConcluded="NOASSERTION",
            licenseDeclared="NOASSERTION",copyrightText="NOASSERTION",
            sourceInfo=", ".join(sorted(origins))))
    return rows


def package_relationships(packages, binary_name, companion):
    def file_id(name):
        return "SPDXRef-File-staged-"+ap.digest(name.encode())[:16]
    rows=[]
    for p in packages:
        origin=p["sourceInfo"]
        if "client-go-closure" in origin or "client-source" in origin:
            rows.append(dict(spdxElementId=file_id(binary_name),relationshipType="DEPENDS_ON",
                             relatedSpdxElement=p["SPDXID"]))
        if companion and ("cloudflared-go-closure" in origin or "cloudflared-source" in origin):
            rows.append(dict(spdxElementId=file_id("cloudflared"),relationshipType="DEPENDS_ON",
                             relatedSpdxElement=p["SPDXID"]))
        if "go-toolchain" in origin or "ui-frozen-lock" in origin:
            rows.append(dict(spdxElementId=p["SPDXID"],relationshipType="BUILD_DEPENDENCY_OF",
                             relatedSpdxElement=file_id(binary_name),
                             comment="Frozen build input; UI lock includes optional and development packages."
                             if "ui-frozen-lock" in origin else "Go toolchain"))
    return rows


def assemble(directory, flavor, pinset_path, pin, source_root, signer, out):
    directory, source_root, out = map(Path,(directory,source_root,out))
    source,build,receipt,policy=admit(directory,flavor,read(pinset_path),pin)
    from release_platform import recorded_mode, Target
    target=Target(policy["platform"])
    if recorded_mode(build)!="native":
        raise ValueError("native release acceptance required")
    if ap.digest(read(HELPER))!=HELPER_PIN or ap.digest(read(SIGNER))!=SIGNER_PIN:
        raise ValueError("historical authority fixture pin mismatch")
    out.mkdir(parents=True,exist_ok=False)
    stage=out/"stage";stage.mkdir()
    pins=json.loads(read(pinset_path))
    get=lambda name: pinned_read(directory/name,pins[name])
    package={name.removeprefix("package/"):get(name) for name in pins if name.startswith("package/")}
    binary=get("runtime")
    name=ap.BINARIES[flavor]+target.extension
    (stage/name).write_bytes(binary);(stage/name).chmod(0o755)
    for n in ("LICENSE","NOTICE"):
        raw=read(source_root/n)
        expected={r["path"]:r["sha256"] for r in source["files"]}
        if ap.digest(raw)!=expected[n]: raise ValueError("license source mismatch")
        (stage/n).write_bytes(raw)
    if flavor!="runtime":
        for n in ("cloudflared","cloudflared-manifest.json"):
            (stage/n).write_bytes(package[n])
        (stage/"cloudflared").chmod(0o755)
    nonce=ap.digest(b"local release artifact fixture:"+flavor.encode()+bytes.fromhex(pin))
    (out/"source.json").write_bytes(get("source.json"))
    (out/"build.json").write_bytes(get("build.json"))
    run([signer,out/"source.json",out/"build.json",stage/name,nonce,out,flavor])
    artifact=read(out/"artifact-record.json")
    ar=ap.artifact_identity(artifact,ap.digest(artifact))
    stem=ap.BINARIES[flavor]+"-v0.0.0-local-"+target.goos+"-"+target.goarch
    report=stage/(stem+"-licenses.txt")
    report_flavor="client" if flavor=="full" else flavor
    run([source_root/"scripts/build_artifact_license_report.sh","--flavor",report_flavor,
         "--goos",target.goos,"--goarch",target.goarch,"--output",report],cwd=source_root)
    seed=out/"seed.spdx.json"
    packages=package_inventory(receipt,package,source_root,source)
    seed.write_bytes(canonical(dict(spdxVersion="SPDX-2.3",dataLicense="CC0-1.0",
        SPDXID="SPDXRef-DOCUMENT",name=name,documentNamespace="https://example.invalid/local/"+nonce,
        creationInfo=dict(created="1980-01-01T00:00:00Z",creators=["Tool: local-release-fixture"]),
        packages=packages,relationships=package_relationships(packages,name,flavor!="runtime"),files=[])))
    sbom=out/(stem+".spdx.json"); archive=out/(stem+".zip")
    run([source_root/"scripts/augment_sbom_files.sh","--input",seed,"--staged-dir",stage,"--output",sbom])
    inventory=ap.snapshot_inventory(stage,sbom,flavor,archive.name)
    run([source_root/"scripts/package_release_archive.sh","--flavor",
         "client" if flavor=="full" else flavor,"--staged-dir",stage,"--sbom",sbom,"--archive",archive])
    if inventory!=ap.snapshot_inventory(stage,sbom,flavor,archive.name):
        raise ValueError("staging changed")
    a,s=read(archive,ap.MAX_ARCHIVE_BYTES),read(sbom,ap.MAX_SBOM_BYTES)
    base=dict(archive_sha256=ap.digest(a),artifact_sha256=ap.digest(artifact),inventory_sha256=ap.digest(inventory))
    manifest=ap.capture(a,artifact,inventory,**base)
    pins=dict(base,archive_manifest_sha256=ap.digest(manifest),sbom_sha256=ap.digest(s),
        sbom_name=sbom.name,license_report_sha256=ap.digest(read(report)),
        companion_binary_sha256=policy["companionSHA256"],
        companion_manifest_sha256=policy["companionManifestSHA256"])
    identity=sp.capture(a,artifact,inventory,manifest,s,**pins)
    expected=ip.Expectation(flavor=flavor,source_sha256=ap.digest(read(directory/"source.json")),
        build_sha256=ap.digest(read(directory/"build.json")),config_sha256=ar["config_sha256"],
        binary_sha256=ap.digest(binary),challenge=nonce,public_key=PUB,
        sbom_identity_sha256=ap.digest(identity),**pins)
    inputs=ip.Inputs(read(directory/"source.json"),read(directory/"build.json"),binary,
        read(out/"signed-config.json"),artifact,a,inventory,manifest,s,identity)
    record=ip.Verifier(expected,HELPER,HELPER_PIN).capture(inputs)
    for n,raw in (("inventory.json",inventory),("archive-manifest.json",manifest),
                  ("sbom-identity.json",identity),("integrated.json",record),
                  ("expectation.json",canonical(dict(vars(expected),public_key=PUB.hex())))):
        (out/n).write_bytes(raw)
    # Detached records bind the entire newer release transaction, including
    # the input anchor. They do not alter the legacy archive allowlist.
    links=canonical(dict(schemaVersion=1,flavor=flavor,head=policy["head"],
        inputPinSHA256=pin,releasePolicySHA256=ap.digest(read(directory/"package/release-policy.json")),
        admissionSHA256=ap.digest(read(directory/"admission.json")),
        viewsSHA256=ap.digest(read(directory/"views.json")),
        outputSHA256=ap.digest(read(directory/"output.json")),
        releaseEvidenceSHA256=ap.digest(read(directory/"package/release-evidence.json")),
        integratedSHA256=ap.digest(record)))
    (out/"release-chain.json").write_bytes(links)
    authority=out/"authority";authority.mkdir(mode=0o700)
    def sign(role,raw,domain=None):
        payload=authority/"payload";payload.write_bytes(raw)
        return subprocess.check_output([str(SIGNER),role,str(payload)]+([domain] if domain else []))
    keys={k:subprocess.check_output([str(SIGNER),k,"public"]) for k in ("root","next")}
    rid=ap.digest(b"local release authority:"+bytes.fromhex(nonce))
    db=authority/"registry";ea.provision(db,rid,keys["root"],HELPER_PIN)
    ledger=CheckpointLedger(db,rid,keys["root"],HELPER,HELPER_PIN,receipt_key=keys["next"])
    grant=ea.grant_bytes(rid,expected,HELPER_PIN)
    ledger.register(grant,sign("root",grant))
    external=authority/"checkpoint"
    CheckpointStore.provision(external,rid,ap.digest(snapshot(ledger)))
    store=CheckpointStore(external,rid,lambda raw:sign("next",raw,"receipt"),
        lambda _:True,helper_path=HELPER,helper_pin=HELPER_PIN)
    KeyGeneration(store,HELPER,HELPER_PIN).initialize(keys["root"])
    def transition(raw):
        return 0,sign("root",canonical(dict(schemaVersion=1,generation=0,receipt=json.loads(raw))),"transition")
    result,receipt_raw,signature=ledger.accept_guarded(nonce,inputs,store,authorize_transition=transition)
    if result!=record: raise ValueError("authority exchange mismatch")
    try: ledger.accept_guarded(nonce,inputs,store,authorize_transition=transition)
    except ValueError: pass
    else: raise ValueError("authority replay accepted")
    (out/"receipt.json").write_bytes(receipt_raw);(out/"receipt.sig").write_bytes(signature)
    print("ASSEMBLED_LOCAL_FIXTURE",flavor,"archive",ap.digest(a),"chain",ap.digest(links),flush=True)


if __name__=="__main__":
    assemble(*sys.argv[1:])
