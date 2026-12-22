"""Release target admission over independently pinned L6.2e inputs.

Policy pins are supplied by a trusted caller. The workflow is a matrix
description, never an authority to approve source or companion bytes.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

import adminui_provenance as ui
import build_provenance as bp
from final_build_provenance import decode, sha, source_binding
from source_provenance import canonical, capture, unique_object

from release_platform import PLATFORMS, FLAVORS, Target, disk_host, record_target
WORKFLOW = ".github/workflows/release.yml"
COMPANIONS = {"full": "pkg/cloudflared/manifest.json",
              "runtime-cloudflared": "pkg/cloudflared/runtime/manifest.json"}


def pin(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def workflow_matrix(raw):
    """Read the explicit include matrix used by the release build job."""
    text = raw.decode("utf-8")
    matches = re.findall(r"(?m)^      matrix:\n        include:\n((?:          - goos: [^\n]+\n            goarch: [^\n]+\n            ext: [^\n]+\n)+)", text)
    if len(matches) != 1:
        raise ValueError("unsupported release workflow matrix")
    rows = re.findall(r"          - goos: ([a-z]+)\n            goarch: ([a-z0-9]+)\n            ext: ([^\n]+)", matches[0])
    platforms = [os_+"/"+arch for os_,arch,_ in rows]
    if len(set(platforms)) != len(platforms) or set(platforms) != set(PLATFORMS):
        raise ValueError("release workflow platform drift")
    if any(ext != ('".exe"' if os_ == 'windows' else '""') for os_,_,ext in rows):
        raise ValueError("release extension mismatch")
    for flavor, target in bp.TARGETS.items():
        if not re.search(r"go build[^\n]*", text) or target not in text:
            raise ValueError("release build target missing: "+flavor)
    if set(bp.TARGETS) != set(FLAVORS):
        raise ValueError("flavor policy drift")
    return tuple((p,f) for p in PLATFORMS for f in FLAVORS)


def admit_source(root, source_raw, policy_raw, policy_pin):
    """Reconstruct clean Git identity and compare it to an external pin."""
    policy = load_policy(policy_raw, policy_pin)
    if sha(source_raw) != policy["sourceSHA256"]:
        raise ValueError("source pin mismatch")
    actual = capture(root, release=True)
    if canonical(actual) != source_raw or actual["head"] != policy["head"]:
        raise ValueError("clean source or HEAD mismatch")
    workflow = (Path(root)/WORKFLOW).read_bytes()
    if sha(workflow) != policy["workflowSHA256"]:
        raise ValueError("workflow pin mismatch")
    workflow_matrix(workflow)
    return actual


def load_policy(raw, expected):
    if not pin(expected) or sha(raw) != expected:
        raise ValueError("independent release policy pin mismatch")
    p = decode(raw)
    fields = {"schemaVersion","sourceSHA256","head","workflowSHA256","platform","flavor",
              "goViewSHA256","buildSHA256","closureSHA256","uiSHA256",
              "companionSHA256","companionManifestSHA256","companionRecordSHA256"}
    if set(p) != fields or p["schemaVersion"] != 1:
        raise ValueError("release policy schema")
    if p["platform"] not in PLATFORMS or p["flavor"] not in FLAVORS:
        raise ValueError("release target")
    if type(p["head"]) is not str or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", p["head"]) is None:
        raise ValueError("release HEAD")
    for k in ("sourceSHA256","workflowSHA256","goViewSHA256","buildSHA256","closureSHA256"):
        if not pin(p[k]): raise ValueError("invalid release pin: "+k)
    for k, required in (("uiSHA256",p["flavor"] == "full"),
            ("companionSHA256",p["flavor"] in COMPANIONS),
            ("companionManifestSHA256",p["flavor"] in COMPANIONS),
            ("companionRecordSHA256",p["flavor"] in COMPANIONS)):
        if (required and not pin(p[k])) or (not required and p[k] is not None):
            raise ValueError("unexpected or missing target pin: "+k)
    return p


def go_view_digest(views):
    return sha(canonical(dict(files=views["files"]["go"],
        directories=views["directories"]["go"], origin=views["origins"]["go"])))


@dataclass(frozen=True)
class ReleaseAdmission:
    policy: bytes
    policy_pin: str
    ui_record: bytes | None = None
    companion: bytes | None = None
    companion_manifest: bytes | None = None
    companion_record: bytes | None = None
    companion_closure: bytes | None = None
    companion_metadata: bytes | None = None

    def check(self, authorization, generation, roots=None):
        p = load_policy(self.policy, self.policy_pin)
        r = authorization.check(generation)
        source, views = decode(authorization.source), decode(authorization.views)
        if (source.get("release") is not True or source.get("dirty") is not False
                or source["excludedUntracked"] or any(not f["tracked"] for f in source["files"])
                or sha(authorization.source) != p["sourceSHA256"]
                or source["head"] != p["head"] or r["head"] != p["head"]
                or r["flavor"] != p["flavor"] or r["build"]["target"] != bp.TARGETS[p["flavor"]]
                or r["buildSHA256"] != p["buildSHA256"]
                or r["closureSHA256"] != p["closureSHA256"]
                or go_view_digest(views) != p["goViewSHA256"]):
            raise ValueError("release source or build binding mismatch")
        os_, arch = p["platform"].split("/")
        if (r["build"]["effective"]["GOOS"],r["build"]["effective"]["GOARCH"]) != (os_,arch):
            raise ValueError("release platform mismatch")
        source_binding(authorization.source, views["files"]["src"], p["head"])
        for raw, key in ((self.ui_record,"uiSHA256"),(self.companion,"companionSHA256"),
                         (self.companion_manifest,"companionManifestSHA256"),
                         (self.companion_record,"companionRecordSHA256")):
            if (None if raw is None else sha(raw)) != p[key]:
                raise ValueError("release input pin mismatch: "+key)
        if p["flavor"] in COMPANIONS:
            name = COMPANIONS[p["flavor"]]
            manifest = json.loads(self.companion_manifest, object_pairs_hook=unique_object)
            record = decode(self.companion_record)
            expected = dict(schemaVersion=1, platform=p["platform"],
                manifestSHA256=p["companionManifestSHA256"], binarySHA256=p["companionSHA256"],
                modulePath=manifest["module_path"], moduleVersion=manifest["module_version"],
                moduleSum=manifest["module_sum"], goModSum=manifest["go_mod_sum"])
            if record.get("schemaVersion") == 2:
                build=record.get("build",{})
                expected=dict(schemaVersion=2,platform=p["platform"],
                    manifestSHA256=p["companionManifestSHA256"],binarySHA256=p["companionSHA256"],
                    modulePath=manifest["module_path"],moduleVersion=manifest["module_version"],
                    moduleSum=manifest["module_sum"],goModSum=manifest["go_mod_sum"],build=build)
                if record["platform"]!=p["platform"] or (build.get("versionOutput") is not None and
                        manifest["version"] not in build["versionOutput"]):
                    raise ValueError("companion target or version mismatch")
                fields={"schemaVersion","sourceSHA256","goViewSHA256","effective","flags",
                        "package","module","closureSHA256","metadataSHA256","versionOutput","binarySHA256"}
                if (set(build)!=fields or build["schemaVersion"]!=1
                    or build["sourceSHA256"]!=p["sourceSHA256"] or build["goViewSHA256"]!=p["goViewSHA256"]
                    or build["binarySHA256"]!=p["companionSHA256"]
                    or build["package"]!=manifest["package_path"]
                    or build["module"]!=manifest["module_path"]+"@"+manifest["module_version"]
                    or build["flags"]!=["-p=1","-mod=readonly","-trimpath","-buildvcs=false"]
                    or build["effective"].get("GOVERSION")!=r["build"]["toolchain"]["version"]
                    or any(build["effective"].get(k)!=v for k,v in dict(GOOS=Target(p["platform"]).goos,GOARCH=Target(p["platform"]).goarch,
                        CGO_ENABLED="0",GOFLAGS="",GOWORK="off",GOTOOLCHAIN="local",GOENV="",GOEXPERIMENT="").items())
                    or (build["versionOutput"] is not None and manifest["version"] not in build["versionOutput"])
                    or self.companion_closure is None or self.companion_metadata is None
                    or sha(self.companion_closure)!=build["closureSHA256"]
                    or sha(self.companion_metadata)!=build["metadataSHA256"]):
                    raise ValueError("companion build proof mismatch")
                closure=decode(self.companion_closure)
                metadata=self.companion_metadata.decode()
                if (set(closure)!={"schemaVersion","modules","packages","replacements"} or closure["schemaVersion"]!=1
                    or manifest["package_path"] not in closure["packages"]
                    or "path\t"+manifest["package_path"] not in metadata):
                    raise ValueError("companion dependency proof")
                for module in closure["modules"].values():
                    if "\t"+module["Path"]+"\t"+module["Version"]+"\t"+module["Sum"] not in metadata:
                        raise ValueError("companion metadata dependency")
            elif self.companion_closure is not None or self.companion_metadata is not None:
                raise ValueError("unexpected companion build proof")
            if (sha(self.companion_manifest) != views["files"]["src"][name]["sha256"]
                or p["platform"] not in manifest["platforms"] or record != expected):
                raise ValueError("companion provenance mismatch")
        elif self.companion_closure is not None or self.companion_metadata is not None:
            raise ValueError("unexpected companion proof")
        if self.ui_record is not None:
            record = decode(self.ui_record)
            if (record.get("sourceSHA256") != p["sourceSHA256"] or
                record.get("scope") != "adminui-generated-assets" or not record.get("toolchain")):
                raise ValueError("UI source or toolchain mismatch")
        if roots is not None:
            root = Path(roots[0])
            if sha((root/WORKFLOW).read_bytes()) != p["workflowSHA256"]:
                raise ValueError("sealed workflow mismatch")
            workflow_matrix((root/WORKFLOW).read_bytes())
            if self.ui_record is not None:
                record = decode(self.ui_record)
                actual = ui.asset_manifest(root/"pkg/adminui/assets", authorization.source,
                        ui.source_inputs(root, authorization.source), record["toolchain"])
                if canonical(actual) != self.ui_record:
                    raise ValueError("sealed UI assets mismatch")
                tool=record["toolchain"]
                if "sealedViewsSHA256" in tool:
                    package=json.loads((root/"package.json").read_bytes())
                    expected_pnpm=package["packageManager"].split("@",1)[1].split("+",1)[0]
                    if tool.get("node")!=package["engines"]["node"] or tool.get("pnpm")!=expected_pnpm:
                        raise ValueError("UI toolchain source pin mismatch")
            if p["flavor"] in COMPANIONS:
                if (root/COMPANIONS[p["flavor"]]).read_bytes() != self.companion_manifest:
                    raise ValueError("sealed companion manifest mismatch")
        return p

    def executable_target(self, authorization, generation):
        p = self.check(authorization, generation)
        from release_platform import recorded_mode
        receipt=authorization.check(generation)
        if p["flavor"] in COMPANIONS:
            companion=decode(self.companion_record)
            if companion.get("schemaVersion") != 2:
                raise ValueError("sealed companion build proof required")
            version=companion["build"].get("versionOutput")
            mode=recorded_mode(receipt["build"])
            if (mode=="native" and not isinstance(version,str)) or (mode=="cross" and version is not None):
                raise ValueError("companion verification mode mismatch")
        if p["flavor"] == "full":
            tool=decode(self.ui_record)["toolchain"]
            if (set(tool)!={"node","pnpm","esbuildSHA256","sealedViewsSHA256"}
                    or not pin(tool["esbuildSHA256"]) or not pin(tool["sealedViewsSHA256"])):
                raise ValueError("sealed UI build proof required")
        disk_host()  # The sandbox host is independent of the Go target.
        if record_target(receipt["build"]) != Target(p["platform"]):
            raise ValueError("release target mismatch")
        return p


def release_outputs(admission, authorization, generation, result):
    """Prepare a detached package only after the verified build transaction."""
    p = admission.check(authorization, generation)
    if sha(result["binary"]) != result["binarySHA256"]:
        raise ValueError("release binary digest mismatch")
    if result["receipt"] != authorization.receipt:
        raise ValueError("release admission receipt mismatch")
    names = {"full": "tunnel-client", "runtime": "tunnel-client-runtime",
             "runtime-cloudflared": "tunnel-client-runtime-cloudflared"}
    ext = Target(p["platform"]).extension
    files = {names[p["flavor"]] + ext: result["binary"]}
    if p["flavor"] in COMPANIONS:
        files["cloudflared" + ext] = admission.companion
        files["cloudflared-manifest.json"] = admission.companion_manifest
        files["cloudflared-provenance.json"] = admission.companion_record
    if admission.companion_closure is not None:
        files["cloudflared-closure.json"] = admission.companion_closure
        files["cloudflared-metadata.txt"] = admission.companion_metadata
    if admission.ui_record is not None:
        files["adminui-provenance.json"] = admission.ui_record
    files["release-policy.json"] = admission.policy
    from release_platform import recorded_mode
    receipt=authorization.check(generation)
    if sha(result["build"])!=receipt["buildSHA256"]:
        raise ValueError("release output build mismatch")
    mode=result.get("verification","native")
    if mode!=("native" if recorded_mode(receipt["build"])=="native" else "cross-metadata-only"):
        raise ValueError("release output host verification mismatch")
    if mode not in ("native","cross-metadata-only") or (mode=="cross-metadata-only" and result.get("version") is not None):
        raise ValueError("invalid output verification status")
    if mode=="native" and not result.get("version"):
        raise ValueError("native version verification required")
    files["release-evidence.json"] = canonical(dict(schemaVersion=1, policySHA256=admission.policy_pin,
        head=p["head"], platform=p["platform"], flavor=p["flavor"],
        files={name:sha(raw) for name,raw in files.items()},
        admissionSHA256=sha(result["receipt"]), buildSHA256=sha(result["build"])))
    if mode=="cross-metadata-only":
        evidence=decode(files["release-evidence.json"])
        evidence.update(schemaVersion=2,verification=mode)
        files["release-evidence.json"]=canonical(evidence)
    return files
