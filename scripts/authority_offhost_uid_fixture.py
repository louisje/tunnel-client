"""Isolated real SSH witness and off-host restore drill. No production service is used."""
import argparse
import io
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

from authority_backup_vault import backup, export_bundle
from authority_checkpoint_store import CheckpointStore
from authority_deployment import FILES
from authority_trust_rotation import provision, receipt_epochs
from authority_witness import WitnessClient
from rollback_authority import AuthorityClient, AuthorityServer, ZERO, sha, sign, transition
from source_provenance import canonical


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('host')
    parser.add_argument('evidence')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', args.host):
        raise ValueError('SSH alias required')
    evidence = Path(args.evidence).resolve()
    evidence.mkdir(mode=0o700, exist_ok=True)
    ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
           '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=5', args.host]
    def remote(command, data=b'', check=True):
        p = subprocess.run(ssh + [command], input=data, capture_output=True)
        if check and p.returncode:
            raise RuntimeError(p.stderr.decode(errors='replace')[-2000:])
        return p
    local_host = sha(Path('/etc/machine-id').read_bytes())
    remote_host = remote("sha256sum /etc/machine-id | cut -d' ' -f1").stdout.decode().strip()
    if not re.fullmatch('[0-9a-f]{64}', remote_host) or remote_host == local_host:
        raise ValueError('distinct host identity required')
    root = remote('mktemp -d /tmp/l7-offhost.XXXXXXXX').stdout.decode().strip()
    if not re.fullmatch(r'/tmp/l7-offhost\.[A-Za-z0-9]{8}', root):
        raise ValueError('unexpected remote staging path')
    def worker(action, data=b'', check=True):
        cmd = shlex.join(['sudo', '-n', '-u', 'nobody', '/usr/bin/python3', '-I', '-B', '/run/' + root.split('/')[-1] + '/authority_offhost_worker.py', root, action])
        return remote(cmd, data, check)
    try:
        stream = io.BytesIO()
        staged = {}
        with tarfile.open(fileobj=stream, mode='w') as archive:
            for name in (*FILES, 'authority_backup_vault.py', 'authority_offhost_worker.py'):
                data = (Path(__file__).parent / name).read_bytes()
                staged[name] = sha(data)
                entry = tarfile.TarInfo(name)
                entry.size, entry.mode = len(data), 0o600
                archive.addfile(entry, io.BytesIO(data))
        remote('tar -xf - -C ' + shlex.quote(root), stream.getvalue())
        code_root = '/run/' + root.split('/')[-1]
        remote('sudo -n mkdir -m 0755 ' + shlex.quote(code_root)
               + ' && sudo -n cp -a ' + shlex.quote(root + '/.') + ' ' + shlex.quote(code_root)
               + ' && sudo -n chown -R root:root ' + shlex.quote(code_root)
               + ' && sudo -n chmod -R a+rX,go-w ' + shlex.quote(code_root)
               + ' && sudo -n chown nobody:nogroup ' + shlex.quote(root))

        with tempfile.TemporaryDirectory(prefix='l7-local-drill-') as tmp:
            base = Path(tmp)
            local, vault = base / 'authority', base / 'vault'
            local.mkdir(mode=0o700)
            vault.mkdir(mode=0o700)
            def keys(name):
                p = base / (name + '.pem')
                subprocess.run(['/usr/bin/openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(p)],
                               check=True, capture_output=True)
                der = subprocess.run(['/usr/bin/openssl', 'pkey', '-in', str(p), '-pubout', '-outform', 'DER'],
                                     check=True, capture_output=True).stdout
                return p, der[-32:]
            writer, w = keys('writer')
            receipt, r = keys('receipt')
            recovery, k = keys('recovery')
            registry = sha(os.urandom(32))
            db = local / 'checkpoint.sqlite'
            CheckpointStore.provision(db, registry, ZERO)
            stale = base / 'stale.sqlite'
            shutil.copy2(db, stale)
            trustfile = local / 'trust.json'
            genesis = provision(trustfile, registry, w, r, k)
            trust = trustfile.read_bytes()
            epochs = receipt_epochs(trust, genesis, genesis)
            from rollback_authority import decode
            init = decode(worker('init', canonical(dict(registry=registry, trust=trust.hex(),
                                                          genesis=genesis, head=genesis))).stdout)
            denied = remote('cat ' + shlex.quote(root + '/witness.pem'), check=False)
            if denied.returncode == 0:
                raise ValueError('client can read witness private key')
            denied = remote('sh -c ' + shlex.quote('echo forged > ' + root + '/trust.json'), check=False)
            if denied.returncode == 0:
                raise ValueError('client can modify witness trust')
            if init['host'] != remote_host:
                raise ValueError('remote host identity changed')
            pub = bytes.fromhex(init['public'])
            if pub in (w, r, k):
                raise ValueError('independent witness key required')
            def transport(raw):
                return worker('request', raw).stdout
            witness = WitnessClient(registry, pub, transport)
            server = AuthorityServer(db, registry, receipt, w, witness=witness, receipt_key=r, epochs=epochs)
            client = AuthorityClient(registry, r, lambda raw: sign(writer, raw), server.handle)
            first = sha(b'isolated off-host checkpoint')
            client.advance(ZERO, first)
            if witness.read() != dict(digest=first, generation=1):
                raise ValueError('remote checkpoint mismatch')
            replay = transition(registry, ZERO, first)
            rejected = worker('request', canonical(dict(kind='observe', transition=replay.hex(),
                                                       signature=sign(receipt, replay).hex())), check=False)
            if rejected.returncode == 0:
                raise ValueError('remote replay accepted')
            frame = witness.read_frame()
            identity = backup(db, vault, frame, sha(frame), pub, registry, r, epochs)
            bundle = base / 'backup.bundle'
            export_bundle(vault, identity, bundle, registry, r, epochs, pub)
            bundle_hash = sha(bundle.read_bytes())
            uploaded = decode(worker('bundle', bundle.read_bytes()).stdout)
            if uploaded['sha256'] != bundle_hash:
                raise ValueError('bundle transfer mismatch')
            from authority_witness_rotation import genesis as witness_genesis, proposal, validate_record
            from rollback_authority import decode
            initial_witness = witness_genesis(registry, pub)
            witness_genesis_pin = sha(initial_witness)
            offer = decode(worker('rotation-proposal').stdout)
            new_public = bytes.fromhex(offer['public'])
            expected = proposal(registry, 0, witness_genesis_pin, pub, new_public, 1, first)
            if bytes.fromhex(offer['message']) != expected:
                raise ValueError('remote rotation proposal mismatch')
            rotated = decode(worker('rotate', canonical(dict(message=expected.hex(),
                              recoverySignature=sign(recovery, expected).hex()))).stdout)
            rotated_trust = bytes.fromhex(rotated['trust'])
            verified, witness_epochs = validate_record(rotated_trust, witness_genesis_pin, rotated['head'],
                                                       registry, k, {w, r})
            if verified != new_public:
                raise ValueError('remote witness rotation mismatch')
            pub_before = pub
            pub = new_public
            witness.public = pub
            fresh_frame = witness.read_frame()
            if witness.read() != dict(digest=first, generation=1):
                raise ValueError('rotated witness checkpoint mismatch')
            original = sha(db.read_bytes())
            # Real recovery occurs on the other machine, without exporting any private key.
            restored = decode(worker('restore', canonical(dict(identity=identity, frame=fresh_frame.hex(),
                                                              framePin=sha(fresh_frame)))).stdout)
            if restored != dict(databaseSHA256=original, bundleSHA256=bundle_hash, host=remote_host):
                raise ValueError('remote restore mismatch')
            shutil.copyfile(stale, db)
            try:
                client.read()
            except ValueError:
                pass
            else:
                raise ValueError('local rollback accepted')
            report = dict(hostAlias=args.host, localMachineIDHash=local_host, remoteMachineIDHash=remote_host,
                          registry=registry, authorityTrust=trust.hex(), authorityGenesis=genesis,
                          recoveryPublic=k.hex(), witnessGenesis=witness_genesis_pin,
                          stagedSourceSHA256=staged, backupAnchor=frame.hex(),
                          witnessPublic=pub.hex(), previousWitnessPublic=pub_before.hex(),
                          witnessRotationHead=rotated['head'], witnessRotationRecord=rotated_trust.hex(),
                          independentUIDVerified=True, witnessRotationVerified=True, checkpoint=first, generation=1,
                          anchorSHA256=sha(fresh_frame), anchor=fresh_frame.hex(), backupIdentity=identity,
                          bundleSHA256=bundle_hash, restoredDatabaseSHA256=original,
                          remoteReplayRejected=True, localRollbackRejected=True,
                          limitation='Temporary nobody UID; SSH transport uses sudo, production forced-command integration unverified')
            (evidence / 'offhost-report.json').write_bytes(canonical(report))
            print('PASS real SSH witness, replay rejection, off-host bundle transfer and restore')
            print('PASS local rollback rejected by remote witness')
    finally:
        remote('sudo -n rm -rf -- ' + shlex.quote(root) + ' ' + shlex.quote('/run/' + root.split('/')[-1]), check=False)


if __name__ == '__main__':
    main()
