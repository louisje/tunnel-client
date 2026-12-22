import copy
import io
import json
import stat
import unittest
import warnings
import zipfile

import archive_provenance as ap
from source_provenance import canonical


def zip_bytes(rows, comment=b"", method=zipfile.ZIP_DEFLATED):
    buf = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(buf, "w") as z:
            z.comment = comment
            for name, data, mode in rows:
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = mode << 16
                info.compress_type = method
                z.writestr(info, data)
    return buf.getvalue()


def fixture(flavor, os="linux", arch="arm64"):
    name = ap.BINARIES[flavor]
    ext = ".exe" if os == "windows" else ""
    binary = name + ext
    stem = name + "-v0.0.0-fixture-" + os + "-" + arch
    data = {binary: (b"binary-" + flavor.encode(), 0o755), "LICENSE": (b"license", 0o644),
            "NOTICE": (b"notice", 0o644), stem + "-licenses.txt": (b"licenses", 0o644),
            stem + ".spdx.json": (b"fixture SBOM", 0o644)}
    if flavor in ("full", "runtime-cloudflared"):
        data.update({"cloudflared" + ext: (b"fixture companion", 0o755),
                     "cloudflared-manifest.json": (b"fixture companion metadata", 0o644)})
    artifact = dict(schema=1, flavor=flavor, target=ap.TARGETS[flavor], source_sha256="1"*64,
                    source_head="2"*40, source_dirty=True, build_sha256="3"*64, config_sha256="4"*64,
                    binary_sha256=ap.digest(data[binary][0]), binary_bytes=len(data[binary][0]),
                    go_version="go1.27.5", goos=os, goarch=arch,
                    architecture_level="v8.0" if arch == "arm64" else "v1")
    artifact_raw = json.dumps(artifact, separators=(",", ":")).encode()
    inventory = canonical({"schemaVersion": 1, "flavor": flavor, "archiveName": stem + ".zip",
                           "files": [{"name": n, "size": len(v), "mode": m, "sha256": ap.digest(v)}
                                     for n, (v, m) in sorted(data.items())]})
    rows = [(n, v, stat.S_IFREG | m) for n, (v, m) in sorted(data.items())]
    return artifact_raw, inventory, rows, binary


def pins(archive, artifact, inventory):
    return dict(archive_sha256=ap.digest(archive), artifact_sha256=ap.digest(artifact), inventory_sha256=ap.digest(inventory))


class ArchiveProvenanceTest(unittest.TestCase):
    def test_matrix(self):
        for flavor in ap.BINARIES:
            for os, arch in (("linux", "arm64"), ("windows", "amd64"), ("darwin", "arm64")):
                with self.subTest(flavor=flavor, os=os):
                    artifact, inventory, rows, binary = fixture(flavor, os, arch)
                    archive = zip_bytes(rows)
                    pin = pins(archive, artifact, inventory)
                    manifest = ap.capture(archive, artifact, inventory, **pin)
                    self.assertEqual(ap.verify(manifest, ap.digest(manifest), archive, artifact, inventory, **pin), manifest)
                    self.assertEqual(json.loads(manifest)["binaryName"], binary)
                    # Same inventory but different compression/ZIP comment -> different archive identity.
                    variant = zip_bytes(rows, b"new package", zipfile.ZIP_STORED)
                    vpin = pins(variant, artifact, inventory)
                    self.assertNotEqual(ap.capture(variant, artifact, inventory, **vpin), manifest)
                    with self.assertRaisesRegex(ValueError, "mismatched archive identity"):
                        ap.verify(manifest, ap.digest(manifest), variant, artifact, inventory, **vpin)
                    with self.assertRaisesRegex(ValueError, "independent digest mismatch"):
                        ap.capture(variant, artifact, inventory, **pin)
                    with self.assertRaisesRegex(ValueError, "noncanonical"):
                        ap.verify(manifest + b" ", ap.digest(manifest + b" "), archive, artifact, inventory, **pin)

    def test_replacement(self):
        for flavor in ap.BINARIES:
            artifact, inventory, rows, binary = fixture(flavor)
            data = next(v for n, v, m in rows if n == binary)
            cases = {
                "missing": ([row for row in rows if row[0] != binary], "missing or unexpected"),
                "unexpected": (rows + [("EXTRA", b"x", stat.S_IFREG | 0o644)], "missing or unexpected"),
                "duplicate": (rows + [rows[0]], "duplicate"),
                "case alias": (rows + [("license", b"x", stat.S_IFREG | 0o644)], "aliased"),
                "binary replacement": ([(n, b"x"*len(data) if n == binary else v, m) for n, v, m in rows], "digest mismatch"),
                "mode replacement": ([(n, v, stat.S_IFREG | 0o644 if n == binary else m) for n, v, m in rows], "mode mismatch"),
                "traversal": (rows + [("../escape", b"x", stat.S_IFREG | 0o644)], "unsafe"),
                "absolute": (rows + [("/escape", b"x", stat.S_IFREG | 0o644)], "unsafe"),
                "windows traversal": (rows + [(r"C:\escape", b"x", stat.S_IFREG | 0o644)], "unsafe"),
                "nested": (rows + [("dir/file", b"x", stat.S_IFREG | 0o644)], "unsafe"),
                "windows reserved": (rows + [("CON.txt", b"x", stat.S_IFREG | 0o644)], "unsafe"),
                "symlink": ([(n, b"LICENSE", stat.S_IFLNK | 0o777) if n == binary else (n, v, m) for n,v,m in rows], "regular"),
                "fifo": ([(n, v, stat.S_IFIFO | 0o644) if n == "NOTICE" else (n,v,m) for n,v,m in rows], "regular"),
                "setuid": ([(n, v, m | stat.S_ISUID) if n == binary else (n,v,m) for n,v,m in rows], "regular"),
            }
            for name, (mutated, reason) in cases.items():
                with self.subTest(flavor=flavor, name=name):
                    archive = zip_bytes(mutated)
                    # Re-pin candidate archive bytes: rejection must come from
                    # content/policy, not a stale archive digest.
                    with self.assertRaisesRegex(ValueError, reason):
                        ap.capture(archive, artifact, inventory, **pins(archive, artifact, inventory))

    def test_authority_and_encoding(self):
        artifact, inventory, rows, binary = fixture("runtime")
        archive = zip_bytes(rows)
        pin = pins(archive, artifact, inventory)
        for k in pin:
            bad = dict(pin, **{k:"0"*64})
            with self.subTest(pin=k), self.assertRaisesRegex(ValueError, "independent digest"):
                ap.capture(archive, artifact, inventory, **bad)
        changed = json.loads(inventory)
        item = next(r for r in changed["files"] if r["name"] == binary)
        item["sha256"] = "0"*64
        altered = canonical(changed)
        with self.assertRaisesRegex(ValueError, "approved binary"):
            ap.capture(archive, artifact, altered, **pins(archive, artifact, altered))
        other, _, _, _ = fixture("runtime-cloudflared")
        with self.assertRaisesRegex(ValueError, "approved inventory"):
            ap.capture(archive, other, inventory, **pins(archive, other, inventory))
        # NUL aliases in central/local filenames: zipfile truncates filename,
        # but orig_filename still exposes the original value for rejection.
        nul = archive.replace(b"NOTICE", b"NOT\x00CE")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            ap.capture(nul, artifact, inventory, **pins(nul, artifact, inventory))
        with self.assertRaisesRegex(ValueError, "invalid archive"):
            ap.capture(b"not zip", artifact, inventory, **pins(b"not zip", artifact, inventory))
        modified = copy.deepcopy(json.loads(inventory))
        modified["files"].reverse()
        noncanonical = canonical(modified)
        with self.assertRaisesRegex(ValueError, "allowlist"):
            ap.capture(archive, artifact, noncanonical, **pins(archive, artifact, noncanonical))
        # ZIP local header filename mismatch while central name remains expected.
        local = archive.replace(b"NOTICE", b"NOTICX", 1)
        with self.assertRaisesRegex(ValueError, "invalid archive encoding"):
            ap.capture(local, artifact, inventory, **pins(local, artifact, inventory))


if __name__ == "__main__":
    unittest.main()
