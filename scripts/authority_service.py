"""Systemd-operated L7 authority. Installation and pin provisioning are external."""
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

# -I excludes the script directory. The unit must verify the root-owned
# deployment before invoking this entry point.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_host_policy import enforce, enforce_filesystem
from authority_protected_storage import protected_file, verify_deployment, protected_ancestors
from authority_trust_rotation import validate, receipt_epochs
from authority_protected_storage import validate_database, storage_lock
from external_artifact_authority import private_path
import sqlite3
from contextlib import closing
from authority_unix_transport import _serve, MAX_CONNECTIONS, MAX_WORKERS, REQUEST_SECONDS
from rollback_authority import AuthorityServer, decode, sha
from authority_witness import WitnessClient, ssh_transport, sync_witness
from authority_trust_rotation import key
from source_provenance import canonical


def main():
    config_path = Path(sys.argv[1])
    protected_ancestors(config_path, 0)
    protected_ancestors(Path(__file__).resolve(), 0)
    config = decode(protected_file(config_path, 0, 16384))
    required = {"registryID", "database", "trustFile", "genesisPin", "headPin",
                "deploymentManifest", "deploymentPin", "clientUID", "socket", "checkpointAnchor",
                "witnessHost", "witnessKnownHosts", "witnessKey"}
    if set(config) != required or type(config["clientUID"]) is not int or config["clientUID"] <= 0:
        raise ValueError("invalid authority configuration")
    verify_deployment(Path(__file__).resolve().parent, canonical(config["deploymentManifest"]),
                      config["deploymentPin"], 0)
    enforce()
    database = private_path(config["database"])
    enforce_filesystem(database.parent)
    # The same exclusive lease covers trust loading, validation and serving.
    with storage_lock(database):
        trust = protected_file(config["trustFile"], os.getuid(), 16384)
        registry, keys = validate(trust, config["genesisPin"], config["headPin"])
        record = decode(trust)
        witness_key = key(config["witnessKey"])
        historical = {key(record["writer"]), key(record["receipt"])}
        historical.update(key(r["new"]) for r in record["rotations"])
        if record["version"] != 2 or witness_key in historical or witness_key == key(record["recovery"]):
            raise ValueError("independent recovery and witness roots required")
        known_hosts = Path(config["witnessKnownHosts"])
        protected_ancestors(known_hosts, 0)
        protected_file(known_hosts, 0, 65536)
        identity = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "witness-ssh"
        protected_file(identity, os.getuid(), 16384)
        witness = WitnessClient(registry, witness_key, ssh_transport(
            config["witnessHost"], known_hosts, identity))
        epochs = receipt_epochs(trust, config["genesisPin"], config["headPin"])
        if registry != config["registryID"]:
            raise ValueError("registry identity mismatch")
        if any(Path(str(database) + suffix).exists() for suffix in ("-journal", "-wal", "-shm")):
            raise ValueError("checkpoint sidecar requires recovery")
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT digest,generation,retired FROM state WHERE id=?", (registry,)).fetchone()
        if not row or row[2]:
            raise ValueError("checkpoint unavailable")
        validate_database(database, registry, dict(digest=row[0], generation=row[1]), keys["receipt"],
                          receipt_epochs(trust, config["genesisPin"], config["headPin"]),
                          minimum_anchor=config["checkpointAnchor"])
        sync_witness(database, registry, keys["receipt"], epochs, witness)
        credential = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "receipt.key"
        der = subprocess.run(["/usr/bin/openssl", "pkey", "-in", str(credential), "-pubout",
                              "-outform", "DER"], check=True, capture_output=True).stdout
        if der != bytes.fromhex("302a300506032b6570032100") + keys["receipt"]:
            raise ValueError("receipt credential pin mismatch")
        path = Path(config["socket"])
        stop_r, stop_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        signal.set_wakeup_fd(stop_w)
        signal.signal(signal.SIGTERM, lambda *_: None)
        signal.signal(signal.SIGINT, lambda *_: None)
        os.umask(0o007)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(path))
                try:
                    path.chmod(0o660)
                    authority = AuthorityServer(database, registry, credential, keys["writer"], witness=witness,
                                                receipt_key=keys["receipt"], epochs=epochs)
                    _serve(listener, authority, config["clientUID"], stop_r, lambda: True,
                           MAX_CONNECTIONS, MAX_WORKERS, REQUEST_SECONDS)
                finally:
                    path.unlink(missing_ok=True)
        finally:
            signal.set_wakeup_fd(-1)
            os.close(stop_r)
            os.close(stop_w)


if __name__ == "__main__":
    main()
