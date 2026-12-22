"""Opt-in release-leaf SPDX identity, layered on verified L6.4b archives.

Independent pins and semantic approval of source/build, SBOM generator,
companion origin and license report remain caller responsibilities. This
verifies the file inventory and evidence bytes, not package/license completeness.
"""
import hashlib
import io
import json
import re
import zipfile

import archive_provenance as ap
from source_provenance import canonical, unique_object

MAX_SBOM_BYTES = ap.MAX_SBOM_BYTES
MAX_RECORD_BYTES = ap.MAX_INVENTORY_BYTES
SPDX_ID = re.compile(r"SPDXRef-[A-Za-z0-9.-]+")


def fail(reason):
    raise ValueError(reason)


def parse_inventory(sbom, expected_name, files):
    """Release leaf only: canonical root member names, exact file-ID coverage.

    The SPDX document itself need not be canonically serialized. Its raw digest
    is pinned. SHA256 is mandatory and unique; optional SHA1 is checked against
    actual bytes by capture(). Current release generator emits these algorithms.
    """
    document = json.loads(sbom, object_pairs_hook=unique_object)
    if (not isinstance(document, dict) or document.get("spdxVersion") != "SPDX-2.3"
            or document.get("name") != expected_name):
        fail("SPDX version or flavor mismatch")
    entries = document.get("files")
    described = document.get("documentDescribes")
    if not isinstance(entries, list) or not isinstance(described, list):
        fail("SPDX file inventory or documentDescribes missing")
    if len(entries) != len(files):
        fail("SPDX missing or unexpected file entry")
    seen = {}
    ids = set()
    for entry in entries:
        if not isinstance(entry, dict):
            fail("malformed SPDX file entry")
        name = ap.safe_name(entry.get("fileName"))
        spdx_id = entry.get("SPDXID")
        if name in seen:
            fail("duplicate SPDX file entry")
        if not isinstance(spdx_id, str) or not SPDX_ID.fullmatch(spdx_id) or spdx_id in ids or spdx_id == document.get("SPDXID"):
            fail("invalid or duplicate SPDX file ID")
        if name not in files:
            fail("SPDX unexpected file entry")
        if not isinstance(entry.get("checksums"), list):
            fail("SPDX file checksums missing")
        checksums = {}
        for item in entry["checksums"]:
            if not isinstance(item, dict):
                fail("malformed SPDX checksum")
            algorithm, value = item.get("algorithm"), item.get("checksumValue")
            if not isinstance(algorithm, str) or algorithm not in ("SHA1", "SHA256") or algorithm in checksums:
                fail("duplicate or unsupported SPDX checksum algorithm")
            length = 40 if algorithm == "SHA1" else 64
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{%d}" % length, value):
                fail("malformed SPDX checksum value")
            checksums[algorithm] = value
        if checksums.get("SHA256") != files[name]["sha256"]:
            fail("SPDX SHA256 mismatch")
        seen[name] = {"name": name, "spdxId": spdx_id, "sha256": checksums["SHA256"]}
        if "SHA1" in checksums:
            seen[name]["sha1"] = checksums["SHA1"]
        ids.add(spdx_id)
    if set(seen) != set(files):
        fail("SPDX missing or unexpected file entry")
    if (not all(isinstance(x, str) for x in described) or len(described) != len(set(described))
            or set(described) != ids):
        fail("SPDX documentDescribes must exactly cover file IDs")
    return [seen[name] for name in sorted(seen)]


def capture(archive, artifact, inventory, archive_manifest, sbom, *,
            archive_sha256, artifact_sha256, inventory_sha256, archive_manifest_sha256,
            sbom_sha256, sbom_name, license_report_sha256,
            companion_binary_sha256=None, companion_manifest_sha256=None):
    ap.pinned(sbom, sbom_sha256, MAX_SBOM_BYTES)
    verified = ap.verify(archive_manifest, archive_manifest_sha256, archive, artifact, inventory,
                         archive_sha256=archive_sha256, artifact_sha256=artifact_sha256,
                         inventory_sha256=inventory_sha256)
    record = json.loads(verified)
    artifact_record = ap.artifact_identity(artifact, artifact_sha256)
    stem = record["archiveName"][:-4]
    if sbom_name != stem + ".spdx.json":
        fail("downloadable SPDX name mismatch")
    files = {row["name"]: row for row in record["files"]}
    sidecar = files.pop(sbom_name)
    if sidecar["sha256"] != sbom_sha256 or sidecar["size"] != len(sbom):
        fail("embedded/downloadable SPDX digest mismatch")
    parsed = parse_inventory(sbom, ap.BINARIES[record["flavor"]], files)
    # Verify exact embedded bytes, and optional SHA1 against the same verified
    # immutable archive. No extraction; zipfile fully checks each CRC.
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        if zipped.read(sbom_name) != sbom:
            fail("embedded/downloadable SPDX bytes mismatch")
        for row in parsed:
            if "sha1" in row:
                h = hashlib.sha1(usedforsecurity=False)
                with zipped.open(row["name"]) as stream:
                    for chunk in iter(lambda: stream.read(ap.CHUNK), b""):
                        h.update(chunk)
                if h.hexdigest() != row["sha1"]:
                    fail("SPDX SHA1 mismatch")
    license_name = stem + "-licenses.txt"
    if files[license_name]["sha256"] != license_report_sha256:
        fail("independent license report pin mismatch")
    licenses = [{"name": name, "sha256": files[name]["sha256"]} for name in ("LICENSE", "NOTICE", license_name)]
    companion = None
    if record["flavor"] in ("full", "runtime-cloudflared"):
        binary = "cloudflared.exe" if artifact_record["goos"] == "windows" else "cloudflared"
        if (files[binary]["sha256"] != companion_binary_sha256
                or files["cloudflared-manifest.json"]["sha256"] != companion_manifest_sha256):
            fail("independent companion evidence pin mismatch")
        companion = {"binaryName": binary, "binarySHA256": companion_binary_sha256,
                     "manifestSHA256": companion_manifest_sha256}
    elif companion_binary_sha256 is not None or companion_manifest_sha256 is not None:
        fail("unexpected runtime companion evidence")
    return canonical({"schemaVersion": 1, "flavor": record["flavor"], "archiveName": record["archiveName"],
                      "archiveSHA256": archive_sha256, "archiveManifestSHA256": archive_manifest_sha256,
                      "artifactRecordSHA256": artifact_sha256, "inventorySHA256": inventory_sha256,
                      "sbomName": sbom_name, "sbomSHA256": sbom_sha256, "sbomBytes": len(sbom),
                      "binarySHA256": record["binarySHA256"], "files": parsed,
                      "licenseEvidence": licenses, "companionEvidence": companion})


def verify(raw, record_sha256, archive, artifact, inventory, archive_manifest, sbom, **pins):
    ap.pinned(raw, record_sha256, MAX_RECORD_BYTES)
    result = capture(archive, artifact, inventory, archive_manifest, sbom, **pins)
    if result != raw:
        fail("noncanonical or mismatched SBOM identity")
    return result
