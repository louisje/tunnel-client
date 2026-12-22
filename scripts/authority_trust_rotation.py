"""Offline, dual-signed L7 trust rotation. Pins are provisioned independently."""
import json
import os
from pathlib import Path
import tempfile
import sqlite3
from contextlib import closing

from authority_protected_storage import protected_file, storage_lock, validate_database
from rollback_authority import decode, pin, sha, verify
from source_provenance import canonical

MAX_ROTATIONS = 24


def key(value):
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError("invalid trust key")
    raw = bytes.fromhex(value)
    if raw == bytes(32) or raw.hex() != value:
        raise ValueError("invalid trust key")
    return raw


def genesis(registry, writer, receipt, recovery=None):
    if len(writer) != 32 or len(receipt) != 32 or writer == receipt:
        raise ValueError("independent trust keys required")
    key(writer.hex())
    key(receipt.hex())
    record = dict(version=1, registryID=pin(registry), writer=writer.hex(),
                  receipt=receipt.hex(), rotations=[])
    if recovery is not None:
        if len(recovery) != 32 or recovery in (writer, receipt):
            raise ValueError("independent recovery key required")
        key(recovery.hex())
        record.update(version=2, recovery=recovery.hex())
    return canonical(record)


def proposal(registry, generation, role, old, new, checkpoint_generation, checkpoint_digest):
    if role not in ("writer", "receipt") or type(generation) is not int or generation < 0:
        raise ValueError("invalid rotation")
    if type(checkpoint_generation) is not int or checkpoint_generation < 0:
        raise ValueError("invalid checkpoint generation")
    key(old)
    key(new)
    return canonical(dict(kind="l7-trust-rotation", registryID=pin(registry),
                          generation=generation, role=role, old=old, new=new,
                          checkpointGeneration=checkpoint_generation, checkpointDigest=pin(checkpoint_digest)))



def recovery_proposal(registry, generation, role, old, new, checkpoint_generation,
                      checkpoint_digest, previous_head):
    message = json.loads(proposal(registry, generation, role, old, new,
                                  checkpoint_generation, checkpoint_digest))
    message.update(kind="l7-emergency-recovery", previousHead=pin(previous_head))
    return canonical(message)

def validate(raw, genesis_pin, head_pin):
    if sha(raw) != pin(head_pin):
        raise ValueError("trust head pin mismatch")
    record = decode(raw)
    fields = {"version", "registryID", "writer", "receipt", "rotations"}
    if type(record.get("version")) is not int or record["version"] not in (1, 2):
        raise ValueError("invalid trust record")
    if set(record) != (fields | {"recovery"} if record["version"] == 2 else fields):
        raise ValueError("invalid trust record")
    recovery = key(record["recovery"]) if record["version"] == 2 else None
    initial = genesis(record["registryID"], key(record["writer"]), key(record["receipt"]), recovery)
    if sha(initial) != pin(genesis_pin):
        raise ValueError("trust genesis pin mismatch")
    rotations = record["rotations"]
    if not isinstance(rotations, list) or len(rotations) > MAX_ROTATIONS:
        raise ValueError("rotation capacity exceeded")
    current = {role: record[role] for role in ("writer", "receipt")}
    used = set(current.values())
    if recovery is not None:
        used.add(recovery.hex())
    last_checkpoint = -1
    for generation, entry in enumerate(rotations):
        fields = {"role", "new", "oldSignature", "newSignature", "checkpointGeneration", "checkpointDigest"}
        emergency = set(entry) == fields | {"mode"} and entry["mode"] == "recovery"
        if set(entry) != fields and not emergency:
            raise ValueError("invalid rotation entry")
        if emergency and recovery is None:
            raise ValueError("offline recovery root required")
        role, new = entry["role"], entry["new"]
        if role not in current or new in used:
            raise ValueError("retired or conflicting trust key")
        boundary = entry["checkpointGeneration"]
        if type(boundary) is not int or boundary < last_checkpoint:
            raise ValueError("rotation checkpoint order mismatch")
        last_checkpoint = boundary
        message = proposal(record["registryID"], generation, role, current[role], new,
                           boundary, entry["checkpointDigest"])
        if emergency:
            previous = dict(record, rotations=rotations[:generation])
            message = recovery_proposal(record["registryID"], generation, role, current[role], new,
                                        boundary, entry["checkpointDigest"], sha(canonical(previous)))
        verify(recovery if emergency else key(current[role]), message, bytes.fromhex(entry["oldSignature"]))
        verify(key(new), message, bytes.fromhex(entry["newSignature"]))
        current[role] = new
        used.add(new)
    return record["registryID"], {role: key(v) for role, v in current.items()}



def receipt_epochs(raw, genesis_pin, head_pin):
    validate(raw, genesis_pin, head_pin)
    record = decode(raw)
    from rollback_authority import ZERO
    epochs = [(0, ZERO, key(record["receipt"]))]
    for rotation in record["rotations"]:
        if rotation["role"] == "receipt":
            epochs.append((rotation["checkpointGeneration"], rotation["checkpointDigest"], key(rotation["new"])))
    return epochs


def rotate(path, database, registry, genesis_pin, head_pin, role, new, old_sig, new_sig, *, emergency=False,
           witness_frame=None, witness_pin=None, witness_key=None):
    path = Path(path)
    with storage_lock(path):
        raw = protected_file(path, os.getuid(), 16384)
        actual_registry, current = validate(raw, genesis_pin, head_pin)
        if actual_registry != registry:
            raise ValueError("registry mismatch")
        record = decode(raw)
        generation = len(record["rotations"])
        if generation >= MAX_ROTATIONS or role not in current:
            raise ValueError("rotation unavailable")
        db_path = Path(database)
        if db_path.parent != path.parent:
            raise ValueError("shared authority lease required")
        protected_file(db_path, os.getuid(), 64 << 20)
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT digest,generation,retired FROM state WHERE id=?", (registry,)).fetchone()
        if not row or row[2]:
            raise ValueError("checkpoint unavailable")
        checkpoint, checkpoint_generation = row[:2]
        if record["version"] == 2:
            from authority_witness import anchor
            if (witness_frame is None or witness_key is None or witness_pin is None
                    or sha(witness_frame) != pin(witness_pin)):
                raise ValueError("independent witness anchor required")
            forbidden = {key(record["writer"]), key(record["receipt"]), key(record["recovery"])}
            forbidden.update(key(x["new"]) for x in record["rotations"])
            if witness_key in forbidden or new == witness_key or anchor(witness_frame, witness_key, registry) != dict(
                    digest=checkpoint, generation=checkpoint_generation):
                raise ValueError("witness checkpoint mismatch")
        validate_database(db_path, registry, dict(digest=checkpoint, generation=checkpoint_generation),
                          current["receipt"], receipt_epochs(raw, genesis_pin, head_pin))
        message = proposal(registry, generation, role, current[role].hex(), new.hex(),
                           checkpoint_generation, checkpoint)
        if emergency:
            if record["version"] != 2:
                raise ValueError("offline recovery root required")
            message = recovery_proposal(registry, generation, role, current[role].hex(), new.hex(),
                                        checkpoint_generation, checkpoint, head_pin)
            verify(key(record["recovery"]), message, old_sig)
        else:
            verify(current[role], message, old_sig)
        verify(new, message, new_sig)
        entry = dict(role=role, new=new.hex(), oldSignature=old_sig.hex(), newSignature=new_sig.hex(),
                     checkpointGeneration=checkpoint_generation, checkpointDigest=checkpoint)
        if emergency:
            entry["mode"] = "recovery"
        record["rotations"].append(entry)
        updated = canonical(record)
        validate(updated, genesis_pin, sha(updated))
        fd, temp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(updated)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, path)
            d = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    return sha(updated)


def provision(path, registry, writer, receipt, recovery=None):
    path = Path(path)
    raw = genesis(registry, writer, receipt, recovery)
    with storage_lock(path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        d = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    return sha(raw)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Offline L7 trust rotation")
    parser.add_argument("path")
    parser.add_argument("database")
    parser.add_argument("registry")
    parser.add_argument("genesis_pin")
    parser.add_argument("head_pin")
    parser.add_argument("role", choices=("writer", "receipt"))
    parser.add_argument("new_public_key_hex")
    parser.add_argument("old_signature")
    parser.add_argument("new_signature")
    parser.add_argument("--witness-frame")
    parser.add_argument("--witness-pin")
    parser.add_argument("--witness-key")
    parser.add_argument("--emergency", action="store_true", help="Require the independently provisioned offline recovery root")
    args = parser.parse_args()
    print(rotate(args.path, args.database, args.registry, args.genesis_pin, args.head_pin, args.role,
                 key(args.new_public_key_hex), Path(args.old_signature).read_bytes(),
                 Path(args.new_signature).read_bytes(), emergency=args.emergency,
                 witness_frame=Path(args.witness_frame).read_bytes() if args.witness_frame else None,
                 witness_pin=args.witness_pin, witness_key=key(args.witness_key) if args.witness_key else None))
