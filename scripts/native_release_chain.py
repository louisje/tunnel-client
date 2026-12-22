"""Verify a locally signed release transaction with separately recorded native execution.

A cross build remains a cross build. The caller supplies independent input,
transfer and chain pins and a trusted receipt key. No target binary is run.
"""
import json
from pathlib import Path

import archive_provenance as ap
import integrated_artifact_provenance as ip
from authority_key_generation import verify as verify_signature
from build_provenance import verify_version_output
from final_build_provenance import decode, sha
from release_artifact_integration import admit, read, pinned_read, require
from release_effective_config_fixture import verify_proof
from release_artifact_acceptance import HELPER, HELPER_PIN, PUB, package_inventory, package_relationships
from release_platform import recorded_mode
from source_provenance import canonical, unique_object

RECORDS = ("effective-config-proof.json", "diagnostic.stdout", "diagnostic.stderr",
           "diagnostic-help.txt", "artifact-record.json", "signed-config.json",
           "inventory.json", "archive-manifest.json", "sbom-identity.json",
           "integrated.json", "expectation.json", "receipt.json", "receipt.sig",
           "native/native-attestation.json", "native/version.stdout", "native/version.stderr")
MACHINES = {"linux/amd64": "x86_64", "linux/arm64": "aarch64"}


def attestation_bytes(value):
    """The native collector wire format uses compact JSON."""
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def native_evidence(root, flavor, pins, pin, bundle, transfer_pin, build, policy):
    root, bundle = Path(root), Path(bundle)
    require(isinstance(transfer_pin, str) and len(transfer_pin) == 64
            and all(c in "0123456789abcdef" for c in transfer_pin), "invalid transfer pin")
    mode = recorded_mode(build)
    platform = policy["platform"]
    require(platform in MACHINES and mode in ("native", "cross"), "unsupported native execution target")
    binary_pin = decode(pins)["runtime"]
    native = bundle / "native"
    att_raw = read(native / "native-attestation.json", 16384)
    att = json.loads(att_raw, object_pairs_hook=unique_object)
    require(attestation_bytes(att) == att_raw, "noncanonical native attestation")
    require(set(att) == {"schemaVersion", "kind", "flavor", "platform", "machine", "kernel",
                         "head", "inputPin", "transferPin", "binarySHA256", "versionExit",
                         "versionSHA256", "versionStderrSHA256", "effectiveConfigSHA256", "cloudflared"},
            "native attestation fields")
    require(type(att["schemaVersion"]) is int and att["schemaVersion"] == 1
            and att["kind"] == "local-native-execution" and att["flavor"] == flavor
            and att["platform"] == platform and att["machine"] == MACHINES[platform]
            and isinstance(att["kernel"], str) and bool(att["kernel"])
            and att["head"] == policy["head"] and att["inputPin"] == pin
            and att["transferPin"] == transfer_pin and att["binarySHA256"] == binary_pin
            and type(att["versionExit"]) is int and att["versionExit"] == 0,
            "native attestation identity mismatch")
    for name in ("effective-config-proof.json", "diagnostic.stdout", "diagnostic.stderr", "diagnostic-help.txt"):
        require(read(native / name) == read(bundle / name), "native diagnostic substitution")
    require(sha(read(bundle / "effective-config-proof.json")) == att["effectiveConfigSHA256"]
            and sha(read(native / "version.stdout")) == att["versionSHA256"]
            and sha(read(native / "version.stderr")) == att["versionStderrSHA256"],
            "native output hash mismatch")
    verify_version_output(build, policy["head"], read(native / "version.stdout").decode())
    verify_proof(bundle, flavor, binary_pin)
    if flavor == "runtime":
        require(att["cloudflared"] is None, "unexpected companion")
    else:
        cloud = att["cloudflared"]
        require(isinstance(cloud, dict) and set(cloud) ==
                {"binarySHA256", "exitCode", "stdoutSHA256", "stderrSHA256"}
                and cloud["binarySHA256"] == policy["companionSHA256"]
                and type(cloud["exitCode"]) is int and cloud["exitCode"] == 0
                and cloud["stdoutSHA256"] == sha(read(native / "cloudflared-version.stdout"))
                and cloud["stderrSHA256"] == sha(read(native / "cloudflared-version.stderr")),
                "native companion mismatch")
        manifest = json.loads(pinned_read(root / "package/cloudflared-manifest.json",
                                          decode(pins)["package/cloudflared-manifest.json"]),
                              object_pairs_hook=unique_object)
        require(manifest["version"] in read(native / "cloudflared-version.stdout").decode(),
                "native companion version mismatch")
    return mode


def payload(root, flavor, pins, pin, bundle, transfer_pin):
    root, bundle = Path(root), Path(bundle)
    _, build, _, policy = admit(root, flavor, pins, pin)
    mode = native_evidence(root, flavor, pins, pin, bundle, transfer_pin, build, policy)
    hashes = {name: sha(read(bundle / name)) for name in RECORDS}
    inputs = decode(pins)
    get = lambda n: sha(pinned_read(root / n, inputs[n]))
    return canonical(dict(schemaVersion=4, kind="local-native-release-transaction",
        flavor=flavor, head=policy["head"], platform=policy["platform"],
        buildMode=mode, executionMode="native", inputPinSHA256=pin,
        transferPinSHA256=transfer_pin, releasePolicySHA256=get("package/release-policy.json"),
        outputSHA256=get("output.json"), records=hashes))


def verify(root, flavor, pins, input_pin, bundle, chain_pin, receipt_key, transfer_pin, source_root):
    """Verify the signed chain, its native evidence, and the existing L6.3–L6.5 exchange."""
    bundle = Path(bundle)
    chain = pinned_read(bundle / "release-chain.json", chain_pin)
    verify_signature(ip.helper_snapshot(HELPER, HELPER_PIN), receipt_key, chain,
                     read(bundle / "release-chain.sig"), "receipt")
    require(chain == payload(root, flavor, pins, input_pin, bundle, transfer_pin),
            "native release chain binding mismatch")
    e = decode(read(bundle / "expectation.json"))
    e["public_key"] = bytes.fromhex(e["public_key"])
    hashes = decode(pins)
    require(e["public_key"] == PUB and e["flavor"] == flavor
            and e["source_sha256"] == hashes["source.json"]
            and e["build_sha256"] == hashes["build.json"]
            and e["binary_sha256"] == hashes["runtime"], "native expectation mismatch")
    expected = ip.Expectation(**e)
    inventory = read(bundle / "inventory.json")
    archive_name = ap.safe_name(decode(inventory)["archiveName"])
    sbom_name = ap.safe_name(expected.sbom_name)
    inputs = ip.Inputs(read(Path(root) / "source.json"), read(Path(root) / "build.json"),
        pinned_read(Path(root) / "runtime", hashes["runtime"]), read(bundle / "signed-config.json"),
        read(bundle / "artifact-record.json"), read(bundle / archive_name, ap.MAX_ARCHIVE_BYTES),
        inventory, read(bundle / "archive-manifest.json"), read(bundle / sbom_name, ap.MAX_SBOM_BYTES),
        read(bundle / "sbom-identity.json"))
    integrated = read(bundle / "integrated.json")
    ip.Verifier(expected, HELPER, HELPER_PIN).verify(integrated, sha(integrated), inputs)
    source, _, receipt, _ = admit(root, flavor, pins, input_pin)
    package = {}
    if flavor != "runtime":
        for name in ("cloudflared-manifest.json", "cloudflared-closure.json"):
            package[name] = pinned_read(Path(root) / "package" / name, hashes["package/" + name])
    packages = package_inventory(receipt, package, Path(source_root), source)
    sbom = json.loads(read(bundle / sbom_name, ap.MAX_SBOM_BYTES), object_pairs_hook=unique_object)
    require(sbom["packages"] == packages and sbom["relationships"] ==
            package_relationships(packages, ap.BINARIES[flavor], flavor != "runtime"),
            "SBOM dependency graph mismatch")
    ids = {p["SPDXID"] for p in packages} | {f["SPDXID"] for f in sbom["files"]}
    require(all(r["spdxElementId"] in ids and r["relatedSpdxElement"] in ids
                for r in sbom["relationships"]), "SBOM dangling relationship")
    raw = read(bundle / "receipt.json")
    obj = decode(raw)
    require(obj["challenge"] == expected.challenge and obj["recordSHA256"] == sha(integrated),
            "authority receipt mismatch")
    verify_signature(ip.helper_snapshot(HELPER, HELPER_PIN), receipt_key, raw,
                     read(bundle / "receipt.sig"), "receipt")
    return sha(chain)
