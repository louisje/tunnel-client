"""Forced-command entry point for an independently administered SSH witness."""
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_protected_storage import protected_ancestors, protected_file, verify_deployment
from source_provenance import canonical
from authority_witness import Witness
from rollback_authority import decode
from authority_trust_rotation import key, validate
from authority_witness_rotation import validate_record
from authority_witness_journal import WitnessJournal, rotation_validator


def main():
    config_path = Path(sys.argv[1])
    protected_ancestors(config_path, 0)
    protected_ancestors(Path(__file__).resolve(), 0)
    config = decode(protected_file(config_path, 0, 16384))
    journal_root = config.get("journalRoot")
    if set(config) - {"journalRoot"} != {"database", "trustFile", "genesisPin", "headPin", "privateKey", "publicKey", "minimumAnchor", "deploymentManifest", "deploymentPin", "witnessTrustFile", "witnessGenesisPin", "witnessHeadPin"}:
        raise ValueError("invalid witness configuration")
    verify_deployment(Path(__file__).resolve().parent, canonical(config["deploymentManifest"]),
                      config["deploymentPin"], 0)
    protected_ancestors(Path(config["trustFile"]), 0)
    if not journal_root:
        protected_file(config["privateKey"], os.getuid(), 16384)
    if not journal_root and Path(config["privateKey"]).lstat().st_mode & 0o077:
        raise ValueError("private witness credential required")
    trust = protected_file(config["trustFile"], 0, 16384)
    protected_ancestors(Path(config["witnessTrustFile"]), 0)
    authority_record = decode(trust)
    registry, _ = validate(trust, config["genesisPin"], config["headPin"])
    forbidden = {key(authority_record["writer"]), key(authority_record["receipt"])}
    forbidden.update(key(r["new"]) for r in authority_record["rotations"])
    recovery = key(authority_record["recovery"])
    request = sys.stdin.buffer.read(16385)
    if len(request) > 16384:
        raise ValueError("witness request too large")
    def serve_request(private, public, epochs):
        witness = Witness(config["database"], trust, config["genesisPin"], config["headPin"],
                          private, public, config["minimumAnchor"], epochs)
        sys.stdout.buffer.write(witness.handle(request))
        sys.stdout.buffer.flush()

    if journal_root:
        journal = WitnessJournal(journal_root)
        validator = rotation_validator(registry, config["witnessGenesisPin"], recovery,
                                       forbidden, config["database"])
        with journal.lease():
            identity = journal.recover_locked(validator)
            record, private = journal.material(identity)
            public, epochs = validate_record(record, config["witnessGenesisPin"], identity,
                                             registry, recovery, forbidden)
            # The root-protected pin must be an ancestor of the selected record.
            from rollback_authority import sha
            prefix = decode(record)
            rotations = prefix.pop("rotations")
            pins = {sha(canonical(dict(prefix, rotations=rotations[:i])))
                    for i in range(len(rotations) + 1)}
            from authority_witness_journal import public_key
            if config["witnessHeadPin"] not in pins or public_key(private) != public:
                raise ValueError("witness journal pin mismatch")
            serve_request(private, public, epochs)
    else:
        public, epochs = validate_record(protected_file(config["witnessTrustFile"], 0, 16384),
                                        config["witnessGenesisPin"], config["witnessHeadPin"],
                                        registry, recovery, forbidden)
        if public != key(config["publicKey"]):
            raise ValueError("witness public pin mismatch")
        serve_request(config["privateKey"], public, epochs)



if __name__ == "__main__":
    main()
