"""Local release artifact integration. Pins must be supplied independently.

This adapter binds L6.2e disk receipts to the existing L6.3–L6.5
verifiers. Fixture keys and locally created pins are never release authority.
"""
import hashlib
import json
import os
import stat
from pathlib import Path

import archive_provenance as archive
import integrated_artifact_provenance as integrated
import release_matrix_admission as matrix
import sbom_provenance as sbom
from final_build_provenance import decode, sha, source_binding
from source_provenance import canonical


def read(path, limit=256 << 20):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        before = os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError("invalid evidence file: " + str(path))
        raw = f.read(limit + 1)
        after = os.fstat(f.fileno())
    if (len(raw) != before.st_size or
        (before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
        (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
        raise ValueError("evidence changed during read")
    return raw


def pinned_read(path, pin):
    raw = read(path)
    require(matrix.pin(pin) and sha(raw) == pin, "evidence changed after admission")
    return raw


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def snapshot(directory, flavor):
    """Local collector snapshot. An operator must approve its digest separately."""
    directory = Path(directory)
    policy=decode(read(directory/"package/release-policy.json"))
    from release_platform import Target
    target=Target(policy["platform"])
    names = ["source.json", "build.json", "admission.json", "views.json",
             "output.json", "metadata.txt", "version.txt", "runtime",
             "package/release-policy.json", "package/release-evidence.json",
             "package/" + archive.BINARIES[flavor]+target.extension]
    if flavor != "runtime":
        names += ["package/" + n for n in ("cloudflared"+target.extension, "cloudflared-manifest.json",
                  "cloudflared-provenance.json", "cloudflared-closure.json", "cloudflared-metadata.txt")]
    if flavor == "full":
        names += ["package/adminui-provenance.json"]
    return {name: sha(read(directory / name)) for name in sorted(names)}


def metadata_modules(raw, modules):
    """Compare selected module identities with Go's embedded build metadata."""
    actual=[]
    for line in raw.decode().splitlines():
        fields=line.strip().split("\t")
        if fields[0] == "dep" and len(fields) in (3,4):
            actual.append(tuple((fields[1],fields[2],fields[3] if len(fields)==4 else "")))
        elif fields[0] == "=>" and len(fields) in (3,4):
            require(bool(actual), "orphan module replacement")
            actual[-1]=(fields[1],fields[2],fields[3] if len(fields)==4 else "")
    expected={(m["Path"],m.get("Version",""),m.get("Sum","")) for m in modules.values()}
    require(len(actual)==len(set(actual)) and set(actual)==expected, "binary dependency closure mismatch")


def admit(directory, flavor, pinset, independent_pin):
    require(matrix.pin(independent_pin) and sha(pinset) == independent_pin, "independent pin mismatch")
    pins = decode(pinset)
    require(pins == snapshot(directory, flavor), "cross-flavor or input pin mismatch")
    root = Path(directory)
    raw = lambda name: pinned_read(root / name, pins[name])
    source, build, receipt, views, output = (decode(raw(n + ".json")) for n in
                                           ("source", "build", "admission", "views", "output"))
    policy_raw = raw("package/release-policy.json")
    policy = matrix.load_policy(policy_raw, sha(policy_raw))
    require(policy["flavor"] == flavor and source["release"] is True and not source["dirty"]
            and source["head"] == policy["head"] == receipt["head"]
            and sha(raw("source.json")) == policy["sourceSHA256"] == receipt["sourceSHA256"]
            and build["flavor"] == receipt["flavor"] == flavor
            and build == receipt["build"] and build["target"] == archive.TARGETS[flavor]
            and sha(raw("build.json")) == policy["buildSHA256"] == receipt["buildSHA256"] == output["buildSHA256"]
            and sha(raw("admission.json")) == output["admissionSHA256"]
            and sha(raw("views.json")) == receipt["viewsSHA256"]
            and matrix.go_view_digest(views) == policy["goViewSHA256"]
            and sha(canonical(receipt["closure"])) == receipt["closureSHA256"] == policy["closureSHA256"],
            "release receipt binding mismatch")
    source_binding(raw("source.json"), views["files"]["src"], policy["head"])
    from release_platform import Target
    target=Target(policy["platform"])
    require(all(build["effective"][k] == v for k,v in
                {"GOOS":target.goos,"GOARCH":target.goarch}.items()),"platform mismatch")
    binary = raw("runtime")
    require(sha(binary) == output["binarySHA256"] == sha(raw("package/" + archive.BINARIES[flavor]+target.extension)),
            "output transaction mismatch")
    evidence = decode(raw("package/release-evidence.json"))
    require(evidence["flavor"] == flavor and evidence["head"] == policy["head"]
            and evidence["platform"] == policy["platform"] and evidence["policySHA256"] == sha(policy_raw)
            and evidence["admissionSHA256"] == output["admissionSHA256"]
            and evidence["buildSHA256"] == output["buildSHA256"], "release evidence mismatch")
    import build_provenance as bp
    from release_platform import recorded_mode
    bp.verify_binary_metadata(build,raw("metadata.txt").decode())
    mode=recorded_mode(build)
    if evidence.get("schemaVersion")==2:
        require(mode=="cross" and evidence.get("verification")=="cross-metadata-only" and raw("version.txt")==b""
                and output.get("verification")=="cross-metadata-only", "cross verification mismatch")
    else:
        require(mode=="native" and evidence.get("schemaVersion")==1 and bool(raw("version.txt").strip())
                and output.get("verification","native")=="native", "native verification missing")
    from release_platform import verify_executable
    verify_executable(binary,target)
    if mode=="native":
        bp.verify_version_output(build,policy["head"],raw("version.txt").decode())
    expected_names = {n.removeprefix("package/") for n in pins if n.startswith("package/")}
    expected_names.remove("release-evidence.json")
    require(set(evidence["files"]) == expected_names and all(
        sha(raw("package/" + n)) == h for n, h in evidence["files"].items()), "package inventory mismatch")
    for name, key in (("adminui-provenance.json", "uiSHA256"), ("cloudflared"+target.extension, "companionSHA256"),
                      ("cloudflared-manifest.json", "companionManifestSHA256"),
                      ("cloudflared-provenance.json", "companionRecordSHA256")):
        require((sha(raw("package/" + name)) if "package/" + name in pins else None) == policy[key],
                "release policy leaf mismatch: " + name)
    metadata_modules(raw("metadata.txt"), receipt["closure"]["modules"])
    if flavor != "runtime":
        companion = decode(raw("package/cloudflared-provenance.json"))
        require(companion["binarySHA256"] == policy["companionSHA256"]
                and companion["manifestSHA256"] == policy["companionManifestSHA256"]
                and companion["build"]["closureSHA256"] == sha(raw("package/cloudflared-closure.json"))
                and companion["build"]["metadataSHA256"] == sha(raw("package/cloudflared-metadata.txt")),
                "companion proof mismatch")
        verify_executable(raw("package/cloudflared"+target.extension),target)
        version=companion["build"]["versionOutput"]
        require(companion["platform"]==target.platform and
            ((isinstance(version,str) and bool(version)) if mode=="native" else version is None),
            "companion verification mode mismatch")
        metadata_modules(raw("package/cloudflared-metadata.txt"), decode(raw("package/cloudflared-closure.json"))["modules"])
    return source, build, receipt, policy
