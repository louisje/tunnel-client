"""Collect local native evidence for a pinned transferred release.

Run only on the matching Linux target. The caller supplies independently
approved input and transfer pins. This collector never builds or starts a daemon.
"""
import json
import platform
from pathlib import Path

from build_provenance import verify_version_output
from final_build_provenance import decode, sha
from release_artifact_integration import admit, read, pinned_read, require
from release_effective_config_fixture import ENV, run_sealed
from native_release_chain import attestation_bytes
from release_platform import Target, disk_host
from source_provenance import canonical, unique_object


def collect(transfer_root, flavor, pins, input_pin, transfer_pin, output):
    transfer_root, output = Path(transfer_root), Path(output)
    manifest = pinned_read(transfer_root / "TRANSFER-SHA256SUMS", transfer_pin)
    entries = {}
    for line in manifest.decode("ascii").splitlines():
        digest, name = line.split("  ", 1)
        require(name not in entries and not name.startswith("/") and
                all(part not in ("", ".", "..") for part in name.split("/")),
                "invalid transfer manifest path")
        entries[name] = digest
    require(entries.get(flavor + ".pins.json") == input_pin and
            pinned_read(transfer_root / (flavor + ".pins.json"), input_pin) == pins,
            "transfer input pin mismatch")
    root = transfer_root / "builds" / flavor
    _, build, _, policy = admit(root, flavor, pins, input_pin)
    target = Target(policy["platform"])
    require(target.goos == "linux" and disk_host() == target, "native Linux target required")
    machine = platform.machine()
    require(machine == {"amd64": "x86_64", "arm64": "aarch64"}[target.goarch],
            "native machine mismatch")
    hashes = decode(pins)
    def transferred(name, expected):
        require(entries.get(name) == expected, "transfer entry mismatch")
        return pinned_read(transfer_root / name, expected)
    binary = transferred("builds/" + flavor + "/runtime", hashes["runtime"])
    signed_name = "artifacts/" + flavor + "/signed-config.json"
    require(signed_name in entries, "signed config transfer entry missing")
    signed = transferred(signed_name, entries[signed_name])
    record = json.loads(signed, object_pairs_hook=unique_object)["record"]
    require(record["artifact_sha256"] == sha(binary) and
            record["build_sha256"] == hashes["build.json"] and record["flavor"] == flavor,
            "signed config identity mismatch")
    output.mkdir(parents=True, exist_ok=False)
    native = output / "native"
    native.mkdir()
    def capture(raw, args, env):
        result = run_sealed(raw, args) if env is None else run_sealed(raw, args, env=env)
        return result
    version = capture(binary, ["--version"], {})
    (native / "version.stdout").write_bytes(version.stdout)
    (native / "version.stderr").write_bytes(version.stderr)
    require(version.returncode == 0, "native version failed")
    verify_version_output(build, policy["head"], version.stdout.decode())
    help_result = capture(binary, ["run", "--help"], ENV)
    help_raw = help_result.stdout + help_result.stderr
    (native / "diagnostic-help.txt").write_bytes(help_raw)
    require(help_result.returncode == 0 and b"--effective-config" in help_raw, "diagnostic unavailable")
    config = capture(binary, ["run", "--effective-config"], ENV)
    (native / "diagnostic.stdout").write_bytes(config.stdout)
    (native / "diagnostic.stderr").write_bytes(config.stderr)
    require(config.returncode == 0 and json.loads(config.stdout, object_pairs_hook=unique_object) ==
            {"record": record["config"], "sha256": record["config_sha256"]}, "native config mismatch")
    proof = canonical(dict(schemaVersion=1, flavor=flavor, status="passed",
        binarySHA256=sha(binary), signedConfigSHA256=sha(signed), helpSHA256=sha(help_raw),
        stdoutSHA256=sha(config.stdout), stderrSHA256=sha(config.stderr), supported=True, exitCode=0))
    (native / "effective-config-proof.json").write_bytes(proof)
    cloud = None
    if flavor != "runtime":
        name = "package/cloudflared" + target.extension
        companion = transferred("builds/" + flavor + "/" + name, hashes[name])
        result = capture(companion, ["--version"], {})
        (native / "cloudflared-version.stdout").write_bytes(result.stdout)
        (native / "cloudflared-version.stderr").write_bytes(result.stderr)
        manifest = json.loads(pinned_read(root / "package/cloudflared-manifest.json",
            hashes["package/cloudflared-manifest.json"]), object_pairs_hook=unique_object)
        require(result.returncode == 0 and manifest["version"] in result.stdout.decode(),
                "native companion version mismatch")
        cloud = dict(binarySHA256=sha(companion), exitCode=0, stdoutSHA256=sha(result.stdout),
                     stderrSHA256=sha(result.stderr))
    att = attestation_bytes(dict(schemaVersion=1, kind="local-native-execution", platform=target.platform,
        machine=machine, kernel=platform.release(), flavor=flavor, head=policy["head"],
        transferPin=transfer_pin, inputPin=input_pin, binarySHA256=sha(binary), versionExit=0,
        versionSHA256=sha(version.stdout), versionStderrSHA256=sha(version.stderr),
        effectiveConfigSHA256=sha(proof), cloudflared=cloud))
    (native / "native-attestation.json").write_bytes(att)
    return native
