"""Local-only L6.3–L6.5 evidence exchange for a verified final build.

Uses pinned historical test helpers and deterministic fixture keys. It cannot
authorize a release or establish independent production custody.
"""
import json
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
from source_provenance import canonical

SIGNER = Path("/tmp/tunnel-l64d.HrWkmj66/fixture-signer")
AUTH = Path("/tmp/tunnel-l65c-final.ZATCE60w")
PUB = bytes.fromhex("43046bfe4092b3e94994eada15dcc20d8aaa07b658fd3954eb8e0efb8bdca5de")


def pinned(path, digest):
    if ap.digest(path.read_bytes()) != digest:
        raise ValueError("fixture helper pin mismatch: " + str(path))


def main(base):
    base = Path(base).resolve(strict=True)
    src = base / "src"
    evidence = base / "final-evidence"
    pinned(SIGNER, "b947feb297675670e0d15f86a56507051b511b4f2c94ac43a57cf1c0168caec1")
    helper, signer = AUTH/"helper", AUTH/"signer"
    helper_pin = "7dd55f845870b90b0a20560c209c844494166fedb5658176dbd54068aac56a4b"
    pinned(helper, helper_pin)
    pinned(signer, "86b46202c0f3c0e9a019188606f7d986f7849bdbc2bec09c8d7f5a3572ba8102")
    source, build, binary = (evidence/n for n in ("source.json", "build.json", "runtime"))
    output = json.loads((evidence/"output.json").read_bytes())
    if ap.digest(binary.read_bytes()) != output["binarySHA256"] or ap.digest(build.read_bytes()) != output["buildSHA256"]:
        raise ValueError("final output mismatch")
    out = evidence / "chain"
    out.mkdir()
    nonce = ap.digest(b"L6.2e local fixture exchange" + bytes.fromhex(output["binarySHA256"]))
    subprocess.run([str(SIGNER), str(source), str(build), str(binary), nonce, str(out)], check=True)
    artifact = (out/"artifact-record.json").read_bytes()
    ar = json.loads(artifact)
    stage = out/"stage"
    stage.mkdir()
    shutil.copyfile(binary, stage/ap.BINARIES["runtime"])
    (stage/ap.BINARIES["runtime"]).chmod(0o755)
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(src/name, stage/name)
    stem = ap.BINARIES["runtime"] + "-v0.0.0-final-fixture-linux-arm64"
    report = stage/(stem+"-licenses.txt")
    subprocess.run([str(src/"scripts/build_artifact_license_report.sh"), "--flavor", "runtime",
                    "--goos", "linux", "--goarch", "arm64", "--output", str(report)], cwd=src, check=True)
    seed = out/"seed.spdx.json"
    seed.write_bytes(canonical(dict(spdxVersion="SPDX-2.3", dataLicense="CC0-1.0",
        SPDXID="SPDXRef-DOCUMENT", name=ap.BINARIES["runtime"],
        documentNamespace="https://example.invalid/final-fixture/"+nonce,
        creationInfo=dict(created="1980-01-01T00:00:00Z", creators=["Tool: local-fixture"]),
        files=[])))
    sbom = out/(stem+".spdx.json")
    archive = out/(stem+".zip")
    subprocess.run([str(src/"scripts/augment_sbom_files.sh"), "--input", str(seed),
                    "--staged-dir", str(stage), "--output", str(sbom)], cwd=src, check=True)
    inventory = ap.snapshot_inventory(stage, sbom, "runtime", archive.name)
    subprocess.run([str(src/"scripts/package_release_archive.sh"), "--flavor", "runtime",
                    "--staged-dir", str(stage), "--sbom", str(sbom), "--archive", str(archive)],
                   cwd=src, check=True)
    if ap.snapshot_inventory(stage, sbom, "runtime", archive.name) != inventory:
        raise ValueError("archive inputs changed")
    archive_raw, sbom_raw = archive.read_bytes(), sbom.read_bytes()
    base_pins = dict(archive_sha256=ap.digest(archive_raw), artifact_sha256=ap.digest(artifact),
                     inventory_sha256=ap.digest(inventory))
    manifest = ap.capture(archive_raw, artifact, inventory, **base_pins)
    pins = dict(base_pins, archive_manifest_sha256=ap.digest(manifest),
                sbom_sha256=ap.digest(sbom_raw), sbom_name=sbom.name,
                license_report_sha256=ap.digest(report.read_bytes()))
    identity = sp.capture(archive_raw, artifact, inventory, manifest, sbom_raw, **pins)
    expected = ip.Expectation(flavor="runtime", source_sha256=ap.digest(source.read_bytes()),
        build_sha256=ap.digest(build.read_bytes()), config_sha256=ar["config_sha256"],
        binary_sha256=ap.digest(binary.read_bytes()), challenge=nonce, public_key=PUB,
        sbom_identity_sha256=ap.digest(identity), **pins)
    inputs = ip.Inputs(source.read_bytes(), build.read_bytes(), binary.read_bytes(),
        (out/"signed-config.json").read_bytes(), artifact, archive_raw, inventory, manifest,
        sbom_raw, identity)
    record = ip.Verifier(expected, helper, helper_pin).capture(inputs)
    (out/"inventory.json").write_bytes(inventory)
    (out/"archive-manifest.json").write_bytes(manifest)
    (out/"sbom-identity.json").write_bytes(identity)
    (out/"integrated.json").write_bytes(record)
    e = dict(vars(expected), public_key=PUB.hex())
    (out/"expectation.json").write_bytes(canonical(e))
    authority = out/"authority"
    authority.mkdir(mode=0o700)
    def sign(role, raw, domain=None):
        payload = authority/"payload"
        payload.write_bytes(raw)
        return subprocess.check_output([str(signer), role, str(payload)] + ([domain] if domain else []))
    keys = {k: subprocess.check_output([str(signer), k, "public"]) for k in ("root","next")}
    rid = ap.digest(b"local final build authority" + bytes.fromhex(nonce))
    db = authority/"registry"
    ea.provision(db, rid, keys["root"], helper_pin)
    ledger = CheckpointLedger(db, rid, keys["root"], helper, helper_pin, receipt_key=keys["next"])
    grant = ea.grant_bytes(rid, expected, helper_pin)
    ledger.register(grant, sign("root", grant))
    external = authority/"checkpoint"
    CheckpointStore.provision(external, rid, ap.digest(snapshot(ledger)))
    store = CheckpointStore(external, rid, lambda raw: sign("next", raw, "receipt"),
                            lambda _: True, helper_path=helper, helper_pin=helper_pin)
    KeyGeneration(store, helper, helper_pin).initialize(keys["root"])
    def transition(raw):
        payload = canonical(dict(schemaVersion=1, generation=0, receipt=json.loads(raw)))
        return 0, sign("root", payload, "transition")
    result, receipt, signature = ledger.accept_guarded(nonce, inputs, store, authorize_transition=transition)
    if result != record:
        raise ValueError("authority output mismatch")
    try:
        ledger.accept_guarded(nonce, inputs, store, authorize_transition=transition)
    except ValueError:
        pass
    else:
        raise ValueError("authority replay accepted")
    (out/"receipt.json").write_bytes(receipt)
    (out/"receipt.sig").write_bytes(signature)
    print("CHAIN_PASS", ap.digest(record), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
