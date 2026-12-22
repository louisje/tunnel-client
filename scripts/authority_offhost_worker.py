"""Ephemeral SSH drill worker. Never use as a production authority endpoint."""
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.exceptions import InvalidSignature
import rollback_authority as ra

# Use the same EVP backend as the production authority.
sign = ra.sign
from authority_checkpoint_store import CheckpointStore
from authority_witness import Witness, anchor
from authority_trust_rotation import validate, receipt_epochs, key
from authority_witness_rotation import genesis as witness_genesis, proposal, prepare, validate_record
from authority_backup_vault import import_bundle, restore
from authority_protected_storage import validate_database
from source_provenance import canonical


def write(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def public(private):
    k = serialization.load_pem_private_key(private.read_bytes(), password=None, backend=default_backend())
    return k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def main():
    root, action = Path(sys.argv[1]), sys.argv[2]
    if (root.parent != Path('/tmp') or not root.name.startswith('l7-offhost.')
            or root.resolve() != root or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077):
        raise ValueError('private drill directory required')
    raw = sys.stdin.buffer.read((64 << 20) + 32781)
    if action == 'init':
        cfg = ra.decode(raw)
        private = Ed25519PrivateKey.generate()
        write(root / 'witness.pem', private.private_bytes(serialization.Encoding.PEM,
              serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        wp = public(root / 'witness.pem')
        wt = witness_genesis(cfg['registry'], wp)
        cfg.update(witnessGenesis=ra.sha(wt), witnessHead=ra.sha(wt))
        write(root / 'config.json', canonical(cfg))
        write(root / 'witness-trust.json', wt)
        write(root / 'trust.json', bytes.fromhex(cfg['trust']))
        CheckpointStore.provision(root / 'witness.sqlite', cfg['registry'], ra.ZERO)
        result = canonical(dict(public=public(root / 'witness.pem').hex(),
                            host=ra.sha(Path('/etc/machine-id').read_bytes())))
    elif action in ('request', 'rotation-proposal', 'rotate', 'restore'):
        cfg = ra.decode((root / 'config.json').read_bytes())
        trust = (root / 'trust.json').read_bytes()
        record = ra.decode(trust)
        registry, keys = validate(trust, cfg['genesis'], cfg['head'])
        forbidden = {key(record['writer']), key(record['receipt'])}
        forbidden.update(key(r['new']) for r in record['rotations'])
        recovery = key(record['recovery'])
        wt = (root / 'witness-trust.json').read_bytes()
        wp, we = validate_record(wt, cfg['witnessGenesis'], cfg['witnessHead'], registry, recovery, forbidden)
        if wp != public(root / 'witness.pem'):
            raise ValueError('witness private key mismatch')
        witness = Witness(root / 'witness.sqlite', trust, cfg['genesis'], cfg['head'],
                          root / 'witness.pem', wp, witness_epochs=we)
        if action == 'request':
            result = witness.handle(raw)
        elif action == 'rotation-proposal':
            private = Ed25519PrivateKey.generate()
            write(root / 'next.pem', private.private_bytes(serialization.Encoding.PEM,
                  serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            new = public(root / 'next.pem')
            digest, generation = witness.state()
            sequence = len(ra.decode(wt)['rotations'])
            msg = proposal(registry, sequence, cfg['witnessHead'], wp, new, generation, digest)
            result = canonical(dict(public=new.hex(), message=msg.hex()))
        elif action == 'rotate':
            request = ra.decode(raw)
            new = public(root / 'next.pem')
            digest, generation = witness.state()
            sequence = len(ra.decode(wt)['rotations'])
            msg = proposal(registry, sequence, cfg['witnessHead'], wp, new, generation, digest)
            if msg.hex() != request['message']:
                raise ValueError('rotation checkpoint changed')
            updated = prepare(wt, cfg['witnessGenesis'], cfg['witnessHead'], registry, recovery, forbidden,
                              root / 'witness.sqlite', new, sign(root / 'witness.pem', msg),
                              sign(root / 'next.pem', msg), bytes.fromhex(request['recoverySignature']))
            write(root / 'witness-trust.next', updated)
            cfg['witnessHead'] = ra.sha(updated)
            write(root / 'config.next', canonical(cfg))
            os.replace(root / 'next.pem', root / 'witness.pem')
            os.replace(root / 'witness-trust.next', root / 'witness-trust.json')
            os.replace(root / 'config.next', root / 'config.json')
            result = canonical(dict(trust=updated.hex(), head=ra.sha(updated)))
        else:
            request = ra.decode(raw)
            epochs = receipt_epochs(trust, cfg['genesis'], cfg['head'])
            vault = root / 'vault'
            vault.mkdir(mode=0o700)
            dest = root / 'recovered'
            dest.mkdir(mode=0o700)
            import_bundle(root / 'backup.bundle', vault, request['identity'], registry, keys['receipt'],
                          epochs, wp, witness_epochs=we)
            frame = bytes.fromhex(request['frame'])
            restore(dest / 'checkpoint.sqlite', vault, request['identity'], frame, request['framePin'],
                    wp, registry, keys['receipt'], epochs, witness_epochs=we)
            result = canonical(dict(databaseSHA256=ra.sha((dest / 'checkpoint.sqlite').read_bytes()),
                                    bundleSHA256=ra.sha((root / 'backup.bundle').read_bytes()),
                                    host=ra.sha(Path('/etc/machine-id').read_bytes())))
    elif action == 'bundle':
        if len(raw) > (64 << 20) + 32768 + 30:
            raise ValueError('bundle too large')
        write(root / 'backup.bundle', raw)
        result = canonical(dict(sha256=ra.sha(raw)))
    else:
        raise ValueError('unknown drill action')
    sys.stdout.buffer.write(result)


if __name__ == '__main__':
    main()
