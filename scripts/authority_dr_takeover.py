"""Fresh-process takeover of an isolated restored primary. No service deployment."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))

from authority_protected_storage import validate_database
from authority_trust_rotation import validate, receipt_epochs
from authority_witness import WitnessClient, ssh_transport
from authority_witness_journal import public_key
from rollback_authority import AuthorityClient, AuthorityServer, decode, sign
from source_provenance import canonical


def main():
    cfg = decode(Path(sys.argv[1]).read_bytes())
    trust = Path(cfg['trust']).read_bytes()
    registry, _ = validate(trust, cfg['genesis'], cfg['genesis'])
    epochs = receipt_epochs(trust, cfg['genesis'], cfg['genesis'])
    writer, receipt = Path(cfg['writer']), Path(cfg['receipt'])
    if public_key(writer).hex() != cfg['writerPublic'] or public_key(receipt).hex() != cfg['receiptPublic']:
        raise ValueError('recovered signing key mismatch')
    w, r = public_key(writer), public_key(receipt)
    witness = WitnessClient(registry, bytes.fromhex(cfg['witnessPublic']),
        ssh_transport('127.0.0.1', cfg['knownHosts'], cfg['sshKey'],
                      port=cfg['port'], username=cfg['user']))
    expected = dict(digest=cfg['before'], generation=cfg['generation'])
    if witness.read() != expected:
        raise ValueError('independent witness mismatch')
    validate_database(cfg['database'], registry, expected, r, epochs)
    server = AuthorityServer(cfg['database'], registry, receipt, w, witness=witness, receipt_key=r, epochs=epochs)
    client = AuthorityClient(registry, r, lambda raw: sign(writer, raw), server.handle)
    client.advance(cfg['before'], cfg['after'])
    if client.read() != cfg['after'] or witness.read() != dict(digest=cfg['after'], generation=cfg['generation'] + 1):
        raise ValueError('takeover verification failed')
    sys.stdout.buffer.write(canonical(dict(digest=cfg['after'], generation=cfg['generation'] + 1)))


if __name__ == '__main__':
    main()
