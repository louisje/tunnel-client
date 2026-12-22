"""Stage an explicit L7 authority code inventory for independent review."""
import argparse
import hashlib
import os
from pathlib import Path

from source_provenance import canonical

FILES = (
    "authority_service.py", "authority_host_policy.py", "authority_trust_rotation.py",
    "authority_anchor_custody.py", "authority_ssh_custody.py", "authority_backup_vault.py", "authority_dr_service.py", "authority_ed25519.py", "authority_key_generation.py", "authority_witness_journal.py", "authority_witness.py", "authority_witness_service.py", "authority_witness_rotation.py",
    "authority_unix_transport.py", "authority_protected_storage.py",
    "rollback_authority.py", "authority_checkpoint_store.py",
    "external_artifact_authority.py", "archive_provenance.py",
    "integrated_artifact_provenance.py", "sbom_provenance.py", "source_provenance.py",
)


def stage(source, destination):
    source, destination = Path(source), Path(destination)
    destination.mkdir(mode=0o700)  # Never overwrite an existing deployment.
    manifest = {}
    for name in FILES:
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid deployment source")
        raw = path.read_bytes()
        (destination / name).write_bytes(raw)
        manifest[name] = hashlib.sha256(raw).hexdigest()
    return canonical(manifest)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source")
    p.add_argument("destination")
    args = p.parse_args()
    manifest = stage(args.source, args.destination)
    print(manifest.decode())
    print("SHA256", hashlib.sha256(manifest).hexdigest())
