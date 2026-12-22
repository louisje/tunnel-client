"""Verify the detached release transaction and its local authority attestation.

The caller supplies independent input/chain pins and a trusted receipt key.
Fixture keys do not establish production authority.
"""
import json
from pathlib import Path
import tempfile
import subprocess

import archive_provenance as ap
import integrated_artifact_provenance as ip
from authority_key_generation import verify as verify_signature
from final_build_provenance import decode, sha
from release_artifact_integration import admit, read, pinned_read, require
from source_provenance import canonical, unique_object
from release_effective_config_fixture import verify_proof
from release_artifact_acceptance import HELPER, HELPER_PIN, PUB, package_inventory, package_relationships


def payload(root, flavor, pins, pin, bundle):
    root, bundle=Path(root), Path(bundle)
    _, build, _, policy=admit(root,flavor,pins,pin)
    from release_platform import recorded_mode
    require(recorded_mode(build)=="native","native release acceptance required")
    verify_proof(bundle,flavor,decode(pins)["runtime"])
    names=("effective-config-proof.json","diagnostic.stdout","diagnostic.stderr","diagnostic-help.txt","artifact-record.json","signed-config.json","inventory.json","archive-manifest.json",
           "sbom-identity.json","integrated.json","expectation.json","receipt.json","receipt.sig")
    hashes={n:sha(read(bundle/n)) for n in names}
    input_hashes=decode(pins)
    get=lambda n: sha(pinned_read(root/n,input_hashes[n]))
    lock_hash=sha(read(bundle/"adminui/pnpm-lock.yaml")) if flavor=="full" else None
    return canonical(dict(schemaVersion=3,kind="local-release-transaction",flavor=flavor,
        uiLockSHA256=lock_hash,
        head=policy["head"],platform=policy["platform"],inputPinSHA256=pin,
        releasePolicySHA256=get("package/release-policy.json"),
        admissionSHA256=get("admission.json"),viewsSHA256=get("views.json"),
        outputSHA256=get("output.json"),
        releaseEvidenceSHA256=get("package/release-evidence.json"),records=hashes))


def verify(root, flavor, pins, input_pin, bundle, chain_pin, receipt_key):
    bundle=Path(bundle)
    chain=pinned_read(bundle/"release-chain.json",chain_pin)
    verify_signature(ip.helper_snapshot(HELPER,HELPER_PIN),receipt_key,chain,
                     read(bundle/"release-chain.sig"),"receipt")
    require(chain==payload(root,flavor,pins,input_pin,bundle),"release chain binding mismatch")
    e=decode(read(bundle/"expectation.json"))
    e["public_key"]=bytes.fromhex(e["public_key"])
    require(e["public_key"]==PUB and e["flavor"]==flavor,"collector or flavor mismatch")
    expected=ip.Expectation(**e)
    inventory=read(bundle/"inventory.json")
    inventory_obj=decode(inventory)
    archive_name=ap.safe_name(inventory_obj["archiveName"])
    sbom_name=ap.safe_name(expected.sbom_name)
    inputs=ip.Inputs(read(Path(root)/"source.json"),read(Path(root)/"build.json"),
        read(Path(root)/"runtime"),read(bundle/"signed-config.json"),read(bundle/"artifact-record.json"),
        read(bundle/archive_name,ap.MAX_ARCHIVE_BYTES),inventory,read(bundle/"archive-manifest.json"),
        read(bundle/sbom_name,ap.MAX_SBOM_BYTES),read(bundle/"sbom-identity.json"))
    integrated=read(bundle/"integrated.json")
    ip.Verifier(expected,HELPER,HELPER_PIN).verify(integrated,sha(integrated),inputs)
    source,_,receipt,_=admit(root,flavor,pins,input_pin)
    package={}
    if flavor!="runtime":
        hashes=decode(pins)
        for name in ("cloudflared-manifest.json","cloudflared-closure.json"):
            package[name]=pinned_read(Path(root)/"package"/name,hashes["package/"+name])
    packages=package_inventory(receipt,package,bundle,source)
    sbom=json.loads(read(bundle/sbom_name,ap.MAX_SBOM_BYTES),object_pairs_hook=unique_object)
    require(sbom["packages"]==packages and sbom["relationships"]==
        package_relationships(packages,ap.BINARIES[flavor],flavor!="runtime"),
        "SBOM dependency graph mismatch")
    ids={p["SPDXID"] for p in packages}|{f["SPDXID"] for f in sbom["files"]}
    require(all(r["spdxElementId"] in ids and r["relatedSpdxElement"] in ids
                for r in sbom["relationships"]),"SBOM dangling relationship")
    receipt=read(bundle/"receipt.json")
    obj=decode(receipt)
    require(obj["challenge"]==expected.challenge and obj["recordSHA256"]==sha(integrated),
            "authority receipt mismatch")
    verify_signature(ip.helper_snapshot(HELPER,HELPER_PIN),receipt_key,receipt,
                     read(bundle/"receipt.sig"),"receipt")
    return sha(chain)


def payload_v4(root, flavor, pins, input_pin, bundle, transfer_pin):
    """Construct the detached native-execution transaction without running binaries."""
    from native_release_chain import payload
    return payload(root, flavor, pins, input_pin, bundle, transfer_pin)


def verify_v4(root, flavor, pins, input_pin, bundle, chain_pin, receipt_key, transfer_pin, source_root):
    """Verify v4 with independently supplied pins and a trusted receipt key."""
    from native_release_chain import verify as verify_native
    return verify_native(root, flavor, pins, input_pin, bundle, chain_pin, receipt_key,
                         transfer_pin, source_root)
