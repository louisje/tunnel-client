"""Restricted SSH disaster-recovery vault endpoint. No caller-selected paths."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_backup_vault import import_bundle, restore, verify_backup, sync_dir
from authority_protected_storage import protected_ancestors, protected_file, validate_database, verify_deployment
from authority_trust_rotation import validate, receipt_epochs, key
from authority_witness import anchor, _ssh_transport
from authority_witness_journal import WitnessJournal
from authority_witness_rotation import validate_record
from rollback_authority import decode, pin, sha, verify
from source_provenance import canonical, unique_object

LIMIT = 2 << 20  # isolated operational drill bound


def dr_ssh_transport(host, known_hosts, identity, *, port=None, username="tunnel-witness"):
    return _ssh_transport(host, known_hosts, identity, "/usr/bin/ssh", port, username, LIMIT)


def decode_large(raw):
    if len(raw) > LIMIT:
        raise ValueError('request capacity exceeded')
    obj = json.loads(raw, object_pairs_hook=unique_object)
    if canonical(obj) != raw:
        raise ValueError('noncanonical recovery message')
    return obj


def main():
    config_path = Path(sys.argv[1])
    protected_ancestors(config_path, 0)
    protected_ancestors(Path(__file__).resolve(), 0)
    cfg = decode(protected_file(config_path, 0, 16384))
    verify_deployment(Path(__file__).resolve().parent, canonical(cfg['manifest']), cfg['manifestPin'], 0)
    trust = protected_file(cfg['trust'], 0, 16384)
    registry, keys = validate(trust, cfg['genesis'], cfg['genesis'])
    record = decode(trust)
    forbidden = {key(record['writer']), key(record['receipt'])}
    forbidden.update(key(r['new']) for r in record['rotations'])
    recovery = key(record['recovery'])
    epochs = receipt_epochs(trust, cfg['genesis'], cfg['genesis'])
    raw = sys.stdin.buffer.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('request capacity exceeded')
    envelope = decode_large(raw)
    if set(envelope) != {'message', 'signature'}:
        raise ValueError('invalid recovery envelope')
    message = bytes.fromhex(envelope['message'])
    verify(recovery, message, bytes.fromhex(envelope['signature']))
    request = decode_large(message)
    if set(request) != {'kind', 'registry', 'nonce', 'identity', 'bundle'} or request['registry'] != registry:
        raise ValueError('invalid recovery request')
    nonce, identity = pin(request['nonce']), pin(request['identity'])
    if request['kind'] not in ('store', 'restore', 'fetch'):
        raise ValueError('invalid recovery action')
    root = Path(cfg['state'])
    journal = WitnessJournal(root / 'journal')
    # Serialize requests and rotation with witness operations.
    with journal.lease():
        trust_record, _ = journal.material(journal.active())
        public, witness_epochs = validate_record(trust_record, cfg['witnessGenesis'], sha(trust_record),
                                                registry, recovery, forbidden)
        frame = protected_file(cfg['anchor'], 0, 16384)
        # The root-owned anchor is updated by the independent custodian.
        state = anchor(frame, public, registry)
        validate_database(root / 'witness.sqlite', registry, state, public, witness_epochs)
        vault = root / 'vault'
        receipts = root / 'requests'
        if sum(1 for _ in receipts.iterdir()) >= 4096:
            raise ValueError('recovery request ledger capacity exhausted')
        fd = os.open(receipts / nonce, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, sha(raw).encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        sync_dir(receipts)
        action = request['kind']
        if action == 'store':
            bundle = bytes.fromhex(request['bundle'])
            path = root / ('upload-' + nonce)
            from authority_backup_vault import write_file
            write_file(path, bundle)
            try:
                import_bundle(path, vault, identity, registry, keys['receipt'], epochs, public,
                              witness_epochs=witness_epochs)
            finally:
                path.unlink()
            result = dict(identity=identity, bundleSHA256=sha(bundle))
        elif action == 'restore':
            if request['bundle']:
                raise ValueError('unexpected bundle')
            destination = root / 'recovered.sqlite'
            restore(destination, vault, identity, frame, sha(frame), public, registry,
                    keys['receipt'], epochs, witness_epochs=witness_epochs)
            result = dict(identity=identity, databaseSHA256=sha(destination.read_bytes()))
        else:
            if request['bundle']:
                raise ValueError('unexpected bundle')
            saved, _ = verify_backup(vault, identity, registry, keys['receipt'], epochs, public,
                                      witness_epochs=witness_epochs)
            if saved != state:
                raise ValueError('backup is stale relative to witness')
            data = protected_file(root / 'recovered.sqlite', os.getuid(), 64 << 20)
            if sha(data) != sha((vault / identity / 'checkpoint.sqlite').read_bytes()):
                raise ValueError('recovered database mismatch')
            result = dict(identity=identity, database=data.hex())
        sys.stdout.buffer.write(canonical(result))


if __name__ == '__main__':
    main()
