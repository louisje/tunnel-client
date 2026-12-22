"""Build the real runtime target from locally staged inputs in a private namespace."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys

from build_input_admission import BuildInputs
from build_provenance import verify_binary_metadata
from dependency_cache_sealing import inventory
from isolated_build import BuildExecutor
from source_provenance import canonical
from toolchain_storage import Budget
from trusted_launcher import seal


def main(base, go, *, provider_factory=None, release_admission=None, source_root=None, flavor="runtime"):
    roots = {name: base / name for name in ("src", "go", "modules")}
    files = {name: inventory(root) for name, root in roots.items()}
    dirs = {name: sorted(p.relative_to(root).as_posix()
                         for p in root.rglob("*") if p.is_dir())
            for name, root in roots.items()}
    receipts = {name: canonical(dict(view=name, files=files[name], directories=dirs[name]))
                for name in roots}
    pins = {name: hashlib.sha256(receipt).hexdigest() for name, receipt in receipts.items()}
    raw = canonical(dict(files=files, directories=dirs, origins=pins))
    limits = {name: 1 + sum(entry["size"] for entry in view.values())
              for name, view in files.items()}
    inputs_budget = Budget(480 * 1024**2)
    inputs = BuildInputs(hashlib.sha256(raw).hexdigest(), inputs_budget, limits, origin_pins=pins)
    generation = inputs.install(roots, raw, origins=receipts)
    workspace_budget = Budget(256 * 1024**2)
    audit = base / "audit"
    subprocess.run(["cc", "-static", str(Path(__file__).with_name("mount_audit_launcher.c")),
                    "-o", str(audit)], check=True)
    data = audit.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    fd = seal(data, digest)
    try:
        scratch_budget = Budget(768 * 1024**2) if provider_factory else None
        provider = provider_factory(generation) if provider_factory else None
        executor = BuildExecutor(inputs, base, workspace_budget, workspace_budget.limit,
                                 launcher_fd=fd, launcher_digest=digest,
                                 scratch_provider=provider, scratch_budget=scratch_budget)
    finally:
        os.close(fd)

    # The fixture acts as the local policy issuer. Release callers must supply
    # independently approved pins and HEAD. The executor rechecks the sealed views.
    from final_build_provenance import authorize, sha
    import shutil
    source = (base / "source.json").read_bytes()
    import json
    if release_admission is not None:
        from release_matrix_admission import admit_source
        admit_source(source_root, source, release_admission.policy, release_admission.policy_pin)
    head = json.loads(source)["head"]
    target = "linux/arm64"
    if release_admission is not None:
        from release_matrix_admission import load_policy
        target = load_policy(release_admission.policy, release_admission.policy_pin)["platform"]
    cache = base / "plan-cache"
    cache.mkdir()
    try:
        authorization = authorize(generation, tuple(roots[n] for n in ("src", "go", "modules")),
                                  source, raw, head, flavor, cache,
                                  source_pin=sha(source), views_pin=sha(raw), target=target)
    finally:
        shutil.rmtree(cache)
    try:
        if release_admission is None:
            result = executor.execute(generation, authorization=authorization)
        else:
            result = executor.execute_release(generation, authorization, release_admission, source_root=source_root)
        evidence = base / "final-evidence"
        evidence.mkdir()
        for name, data in {"runtime": result["binary"], "source.json": result["source"],
                           "views.json": result["views"], "build.json": result["build"],
                           "admission.json": result["receipt"],
                           "metadata.txt": result["metadata"].encode(),
                           "version.txt": (result["version"] or "").encode()}.items():
            (evidence / name).write_bytes(data)
        (evidence / "output.json").write_bytes(canonical(dict(
            schemaVersion=1, verification=result.get("verification","native"), binarySHA256=result["binarySHA256"],
            admissionSHA256=sha(result["receipt"]), buildSHA256=sha(result["build"]))))
        if release_admission is not None:
            from release_matrix_admission import release_outputs
            package = release_outputs(release_admission, authorization, generation, result)
            package_dir = evidence / "package"
            package_dir.mkdir()
            for name, data in package.items():
                (package_dir / name).write_bytes(data)
        print("runtime SHA-256", result["binarySHA256"], flush=True)
    finally:
        executor.close()
    assert inputs_budget.used == 0


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
