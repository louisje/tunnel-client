"""Offline witness key rotation, authorized by the independently held recovery root.

Pins must be updated out of band on both hosts. This module never installs keys.
"""
from contextlib import closing
from pathlib import Path
import sqlite3

from authority_protected_storage import storage_lock, validate_database
from authority_trust_rotation import key, validate
from rollback_authority import ZERO, decode, pin, sha, verify
from source_provenance import canonical


def genesis(registry, public):
    key(public.hex())
    return canonical(dict(version=1, registryID=pin(registry), public=public.hex(), rotations=[]))


def proposal(registry, sequence, previous, old, new, generation, digest, emergency=False):
    if type(sequence) is not int or sequence < 0 or type(generation) is not int or generation < 0:
        raise ValueError('invalid witness generation')
    key(old.hex())
    key(new.hex())
    return canonical(dict(kind='witness-key-rotation', registryID=pin(registry), sequence=sequence,
                          previous=pin(previous), old=old.hex(), new=new.hex(),
                          checkpointGeneration=generation, checkpointDigest=pin(digest),
                          emergency=bool(emergency)))


def validate_record(raw, genesis_pin, head_pin, registry, recovery, forbidden):
    record = decode(raw)
    if (set(record) != {'version', 'registryID', 'public', 'rotations'} or record['version'] != 1
            or record['registryID'] != pin(registry) or type(record['rotations']) is not list
            or len(record['rotations']) > 24 or sha(raw) != pin(head_pin)):
        raise ValueError('invalid witness trust record')
    initial = genesis(registry, key(record['public']))
    if sha(initial) != pin(genesis_pin):
        raise ValueError('witness genesis mismatch')
    current = key(record['public'])
    retired = set(forbidden) | {recovery}
    if current in retired:
        raise ValueError('independent witness key required')
    epochs = [(0, ZERO, current)]
    prefix = decode(initial)
    for i, entry in enumerate(record['rotations']):
        if set(entry) != {'new', 'generation', 'digest', 'emergency', 'oldSignature', 'newSignature', 'recoverySignature'}:
            raise ValueError('invalid witness rotation')
        new = key(entry['new'])
        g, d = entry['generation'], pin(entry['digest'])
        if (type(entry['emergency']) is not bool or new in retired or new == current
                or type(g) is not int or g < epochs[-1][0]
                or (g == epochs[-1][0] and d != epochs[-1][1])):
            raise ValueError('retired witness or invalid checkpoint')
        msg = proposal(registry, i, sha(canonical(prefix)), current, new, g, d, entry['emergency'])
        verify(recovery, msg, bytes.fromhex(entry['recoverySignature']))
        verify(new, msg, bytes.fromhex(entry['newSignature']))
        old_sig = bytes.fromhex(entry['oldSignature'])
        if entry['emergency']:
            if old_sig:
                raise ValueError('emergency rotation must omit old signature')
        else:
            verify(current, msg, old_sig)
        retired.add(current)
        current = new
        epochs.append((g, d, current))
        prefix['rotations'].append(entry)
    return current, epochs


def prepare(raw, genesis_pin, head_pin, registry, recovery, forbidden, database,
            new, old_signature, new_signature, recovery_signature, *, emergency=False):
    """Return a new signed record while holding the offline database lease.

    An administrator independently installs the record and pins after stopping
    the isolated witness. The service rejects a mismatched record or key.
    """
    current, epochs = validate_record(raw, genesis_pin, head_pin, registry, recovery, forbidden)
    record = decode(raw)
    if len(record['rotations']) >= 24:
        raise ValueError('witness rotation capacity exhausted')
    with storage_lock(database):
        with closing(sqlite3.connect(Path(database).as_uri() + '?mode=ro', uri=True)) as db:
            row = db.execute('SELECT digest,generation,retired FROM state WHERE id=?', (registry,)).fetchone()
        if not row or row[2]:
            raise ValueError('witness unavailable')
        digest, generation = row[:2]
        validate_database(database, registry, dict(digest=digest, generation=generation), current, epochs)
        entry = dict(new=new.hex(), generation=generation, digest=digest, emergency=emergency,
                     oldSignature=old_signature.hex(), newSignature=new_signature.hex(),
                     recoverySignature=recovery_signature.hex())
        record['rotations'].append(entry)
        updated = canonical(record)
        validate_record(updated, genesis_pin, sha(updated), registry, recovery, forbidden)
        # Verify signatures against the exact previous head and live checkpoint.
        msg = proposal(registry, len(record['rotations']) - 1, head_pin, current, new,
                       generation, digest, emergency)
        verify(recovery, msg, recovery_signature)
        verify(new, msg, new_signature)
        if not emergency:
            verify(current, msg, old_signature)
        return updated
