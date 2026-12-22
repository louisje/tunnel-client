import copy
import hashlib
import io
import json
import stat
import unittest
import zipfile

import archive_provenance as ap
import sbom_provenance as sp
from archive_provenance_test import fixture, zip_bytes, pins
from source_provenance import canonical


def make_fixture(flavor, os="linux", arch="arm64", mutate=None):
    artifact, inventory, rows, binary = fixture(flavor, os, arch)
    inv = json.loads(inventory)
    sbom_name = inv["archiveName"][:-4] + ".spdx.json"
    payload = [(n,v,m) for n,v,m in rows if n != sbom_name]
    doc = {"spdxVersion":"SPDX-2.3","name":ap.BINARIES[flavor],"SPDXID":"SPDXRef-DOCUMENT",
           "files":[{"fileName":n,"SPDXID":f"SPDXRef-File-{i}","checksums":[
               {"algorithm":"SHA256","checksumValue":ap.digest(v)},
               {"algorithm":"SHA1","checksumValue":hashlib.sha1(v,usedforsecurity=False).hexdigest()}]}
               for i,(n,v,_) in enumerate(payload)]}
    doc["documentDescribes"] = [r["SPDXID"] for r in doc["files"]]
    if mutate:
        mutate(doc)
    sbom = canonical(doc)
    actual = sorted(payload + [(sbom_name,sbom,stat.S_IFREG|0o644)])
    inv["files"] = [{"name":n,"size":len(v),"mode":stat.S_IMODE(m),"sha256":ap.digest(v)} for n,v,m in actual]
    inventory = canonical(inv)
    archive = zip_bytes(actual)
    base = pins(archive,artifact,inventory)
    manifest = ap.capture(archive,artifact,inventory,**base)
    names={n:v for n,v,_ in actual}
    kw=dict(base,archive_manifest_sha256=ap.digest(manifest),sbom_sha256=ap.digest(sbom),
            sbom_name=sbom_name,license_report_sha256=ap.digest(names[inv["archiveName"][:-4]+"-licenses.txt"]))
    if flavor in ("full","runtime-cloudflared"):
        ext=".exe" if os=="windows" else ""
        kw.update(companion_binary_sha256=ap.digest(names["cloudflared"+ext]),
                  companion_manifest_sha256=ap.digest(names["cloudflared-manifest.json"]))
    return (archive,artifact,inventory,manifest,sbom),kw


class SBOMProvenanceTest(unittest.TestCase):
    def test_matrix(self):
        for flavor in ap.BINARIES:
            for os,arch in (("linux","arm64"),("windows","amd64"),("darwin","arm64")):
                with self.subTest(flavor=flavor,os=os):
                    args,kw=make_fixture(flavor,os,arch)
                    raw=sp.capture(*args,**kw)
                    self.assertEqual(sp.verify(raw,ap.digest(raw),*args,**kw),raw)
                    r=json.loads(raw)
                    self.assertEqual(r["sbomSHA256"],kw["sbom_sha256"])
                    self.assertEqual(r["archiveManifestSHA256"],kw["archive_manifest_sha256"])
                    self.assertEqual(r["companionEvidence"] is None,flavor=="runtime")
                    with self.assertRaisesRegex(ValueError,"noncanonical"):
                        sp.verify(raw+b" ",ap.digest(raw+b" "),*args,**kw)
                    with self.assertRaisesRegex(ValueError,"independent digest"):
                        sp.verify(raw,"0"*64,*args,**kw)

    def test_semantic_negatives_with_all_archive_pins_recomputed(self):
        def duplicate_sha(doc):
            doc["files"][0]["checksums"].append(copy.deepcopy(doc["files"][0]["checksums"][0]))
        def extra(doc):
            row=copy.deepcopy(doc["files"][0]);row["fileName"]="EXTRA";row["SPDXID"]="SPDXRef-Extra"
            doc["files"].append(row);doc["documentDescribes"].append(row["SPDXID"])
        cases={
            "missing":(lambda d:d["files"].pop(),"missing or unexpected"),
            "unexpected":(extra,"missing or unexpected"),
            "duplicate filename":(lambda d:d["files"].__setitem__(1,copy.deepcopy(d["files"][0])),"duplicate SPDX file entry"),
            "duplicate ID":(lambda d:d["files"][1].update(SPDXID=d["files"][0]["SPDXID"]),"duplicate SPDX file ID"),
            "wrong flavor":(lambda d:d.update(name="other"),"flavor mismatch"),
            "wrong version":(lambda d:d.update(spdxVersion="SPDX-2.2"),"version or flavor"),
            "alias":(lambda d:d["files"][0].update(fileName="./"+d["files"][0]["fileName"]),"unsafe"),
            "path traversal":(lambda d:d["files"][0].update(fileName="../escape"),"unsafe"),
            "same size unexpected":(lambda d:d["files"][0].update(fileName="EXTRA"),"unexpected"),
            "sha256":(lambda d:d["files"][0]["checksums"][0].update(checksumValue="0"*64),"SHA256 mismatch"),
            "sha1":(lambda d:d["files"][0]["checksums"][1].update(checksumValue="0"*40),"SHA1 mismatch"),
            "duplicate SHA":(duplicate_sha,"duplicate or unsupported"),
            "missing SHA":(lambda d:d["files"][0]["checksums"].pop(0),"SHA256 mismatch"),
            "describes missing":(lambda d:d["documentDescribes"].pop(),"exactly cover"),
            "describes extra":(lambda d:d["documentDescribes"].append("SPDXRef-Extra"),"exactly cover"),
            "describes duplicate":(lambda d:d["documentDescribes"].append(d["documentDescribes"][0]),"exactly cover"),
        }
        for flavor in ap.BINARIES:
            for name,(mutation,reason) in cases.items():
                with self.subTest(flavor=flavor,name=name):
                    args,kw=make_fixture(flavor,mutate=mutation)
                    # Candidate archive and artifact are valid and independently
                    # re-pinned, including the changed embedded SBOM. Semantic
                    # inventory verification must reject the forged sidecar.
                    with self.assertRaisesRegex(ValueError,reason):
                        sp.capture(*args,**kw)

    def test_independent_pins_and_replacement(self):
        for flavor in ap.BINARIES:
            with self.subTest(flavor=flavor):
                args,kw=make_fixture(flavor)
                for k in ("archive_sha256","artifact_sha256","inventory_sha256","archive_manifest_sha256","sbom_sha256"):
                    with self.assertRaisesRegex(ValueError,"independent digest"):
                        sp.capture(*args,**dict(kw,**{k:"0"*64}))
                with self.assertRaisesRegex(ValueError,"license report pin mismatch"):
                    sp.capture(*args,**dict(kw,license_report_sha256="0"*64))
                with self.assertRaisesRegex(ValueError,"name mismatch"):
                    sp.capture(*args,**dict(kw,sbom_name="other.spdx.json"))
                # Re-pin offered downloaded sidecar only, while keeping actual
                # archive's independently approved embedded sidecar unchanged.
                replacement=args[-1]+b" "
                with self.assertRaisesRegex(ValueError,"embedded/downloadable SPDX digest mismatch"):
                    sp.capture(*args[:-1],replacement,**dict(kw,sbom_sha256=ap.digest(replacement)))
                if flavor=="runtime":
                    with self.assertRaisesRegex(ValueError,"unexpected runtime companion"):
                        sp.capture(*args,**dict(kw,companion_binary_sha256="0"*64))
                else:
                    for k in ("companion_binary_sha256","companion_manifest_sha256"):
                        with self.assertRaisesRegex(ValueError,"companion evidence pin mismatch"):
                            sp.capture(*args,**dict(kw,**{k:"0"*64}))

    def test_duplicate_json_key(self):
        for flavor in ap.BINARIES:
            args, kw = make_fixture(flavor)
            archive, artifact, inventory, manifest, valid = args
            files = {r["name"]: r for r in json.loads(manifest)["files"]
                     if r["name"] != kw["sbom_name"]}
            parsed = sp.parse_inventory(valid, ap.BINARIES[flavor], files)
            self.assertEqual({r["name"] for r in parsed}, set(files))
            sp.capture(*args, **kw)
            # Ordinary JSON decoding is last-key-wins: each mutation must
            # decode to exactly the valid document. No unrelated bad inventory.
            checksum = json.loads(valid)["files"][0]["checksums"][0]["checksumValue"].encode()
            cases = {
                "document": (b'"spdxVersion": "SPDX-2.3"',
                             b'"spdxVersion":"SPDX-2.2","spdxVersion":"SPDX-2.3"'),
                "file": (b'"fileName": "LICENSE"',
                         b'"fileName":"UNEXPECTED","fileName":"LICENSE"'),
                "checksum": (b'"checksumValue": "' + checksum + b'"',
                             b'"checksumValue":"' + b"0"*64 + b'","checksumValue":"' + checksum + b'"'),
            }
            for name, (before, after) in cases.items():
                with self.subTest(flavor=flavor, key_scope=name):
                    self.assertIn(before, valid)
                    raw = valid.replace(before, after, 1)
                    self.assertNotEqual(raw, valid)
                    self.assertEqual(json.loads(raw), json.loads(valid))
                    with self.assertRaisesRegex(ValueError, "^duplicate JSON key$"):
                        sp.parse_inventory(raw, ap.BINARIES[flavor], files)

                    # Re-pin the entire candidate archive path, including the
                    # embedded and downloadable sidecar. L6.4b must accept it;
                    # L6.4c must reject specifically the ambiguous JSON key.
                    with zipfile.ZipFile(io.BytesIO(archive)) as z:
                        rows = [(i.filename, raw if i.filename == kw["sbom_name"]
                                 else z.read(i), i.external_attr >> 16)
                                for i in z.infolist()]
                    candidate = zip_bytes(rows)
                    inv = json.loads(inventory)
                    for row in inv["files"]:
                        if row["name"] == kw["sbom_name"]:
                            row.update(size=len(raw), sha256=ap.digest(raw))
                    candidate_inventory = canonical(inv)
                    base = pins(candidate, artifact, candidate_inventory)
                    candidate_manifest = ap.capture(candidate, artifact, candidate_inventory, **base)
                    self.assertEqual(ap.verify(candidate_manifest, ap.digest(candidate_manifest),
                                               candidate, artifact, candidate_inventory, **base),
                                     candidate_manifest)
                    candidate_kw = dict(kw, **base, archive_manifest_sha256=ap.digest(candidate_manifest),
                                        sbom_sha256=ap.digest(raw))
                    with self.assertRaisesRegex(ValueError, "^duplicate JSON key$"):
                        sp.capture(candidate, artifact, candidate_inventory, candidate_manifest, raw,
                                   **candidate_kw)


if __name__ == "__main__":
    unittest.main()
