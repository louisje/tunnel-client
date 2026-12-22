"""Two-host isolated operational recovery drill using restricted SSH commands."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tarfile
import tempfile

from authority_backup_vault import backup, export_bundle
from authority_dr_service import decode_large, dr_ssh_transport
from authority_checkpoint_store import CheckpointStore
from authority_deployment import FILES
from authority_trust_rotation import provision, receipt_epochs
from authority_witness import WitnessClient, ssh_transport
from rollback_authority import AuthorityClient, AuthorityServer, ZERO, decode, sha, sign
from source_provenance import canonical


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('host')
    parser.add_argument('evidence')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', args.host):
        raise ValueError('SSH alias required')
    evidence = Path(args.evidence)
    evidence.mkdir(mode=0o700, exist_ok=True)
    ssh = ['/usr/bin/ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
           '-o', 'UpdateHostKeys=no', args.host]
    def remote(command, data=b''):
        return subprocess.run(ssh + [command], input=data, capture_output=True, check=True).stdout
    local_id = sha(Path('/etc/machine-id').read_bytes())
    remote_id = remote("sha256sum /etc/machine-id | cut -d' ' -f1").decode().strip()
    if not re.fullmatch('[0-9a-f]{64}', remote_id) or remote_id == local_id:
        raise ValueError('distinct hosts required')
    stage = remote('sudo -n mktemp -d /run/l7-dr-stage.XXXXXXXX').decode().strip()
    if not re.fullmatch(r'/run/l7-dr-stage\.[A-Za-z0-9]{8}', stage):
        raise ValueError('invalid staging directory')
    control = tunnel = None
    try:
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w') as tar:
            for name in (*FILES, 'authority_deployment.py', 'authority_dr_custodian_fixture.py'):
                raw = (Path(__file__).parent / name).read_bytes()
                entry = tarfile.TarInfo(name)
                entry.size, entry.mode = len(raw), 0o644
                tar.addfile(entry, io.BytesIO(raw))
        remote('sudo -n tar -xf - -C ' + stage, stream.getvalue())
        control = subprocess.Popen(ssh + ['sudo -n /usr/bin/python3 -I -B ' + stage +
            '/authority_dr_custodian_fixture.py'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        def receive():
            line = control.stdout.readline()
            if not line:
                raise RuntimeError('custodian terminated')
            value = json.loads(line)
            if 'error' in value:
                raise ValueError(value['error'])
            return value
        def call(action, **fields):
            control.stdin.write(json.dumps(dict(action=action, **fields), separators=(',', ':')).encode() + b'\n')
            control.stdin.flush()
            return receive()['ok']
        initial = receive()
        recovery = bytes.fromhex(initial['recovery'])
        with tempfile.TemporaryDirectory(prefix='l7-dr-client-') as tmp:
            root = Path(tmp)
            def keygen(path, sshkey=False):
                cmd = (['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(path)] if sshkey else
                       ['/usr/bin/openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(path)])
                subprocess.run(cmd, check=True, capture_output=True)
                path.chmod(0o600)
                return path
            def pub(path):
                return subprocess.run(['/usr/bin/openssl', 'pkey', '-in', str(path), '-pubout',
                    '-outform', 'DER'], check=True, capture_output=True).stdout[-32:]
            primary = root / 'primary'
            primary.mkdir(mode=0o700)
            writer, receipt = keygen(primary / 'writer'), keygen(primary / 'receipt')
            w, r = pub(writer), pub(receipt)
            registry = sha(os.urandom(32))
            trustpath = root / 'trust'
            genesis = provision(trustpath, registry, w, r, recovery)
            trust = trustpath.read_bytes()
            epochs = receipt_epochs(trust, genesis, genesis)
            witness_ssh, dr_ssh = keygen(primary / 'w-ssh', True), keygen(primary / 'dr-ssh', True)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            config = call('configure', trust=trust.hex(), genesis=genesis, port=port,
                witnessSSH=Path(str(witness_ssh) + '.pub').read_text().strip(),
                drSSH=Path(str(dr_ssh) + '.pub').read_text().strip())
            known = root / 'known_hosts'
            known.write_text('[127.0.0.1]:' + str(port) + ' ' + initial['hostPublic'] + '\n')
            tunnel = subprocess.Popen(['/usr/bin/ssh', '-T', '-o', 'BatchMode=yes', '-o',
                'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no', '-o', 'ExitOnForwardFailure=yes',
                '-L', f'127.0.0.1:{port}:127.0.0.1:{port}', args.host, "printf 'READY\\n'; cat"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if tunnel.stdout.readline() != b'READY\n':
                raise RuntimeError('SSH forwarding failed')
            def transport(identity):
                return ssh_transport('127.0.0.1', known, identity, port=port, username=initial['user'])
            witness_pub = None
            # The genesis record is public; obtain its public key from the custodian.
            # The first read is pinned to the independently provisioned genesis.
            wmeta = call('witness-public')
            witness_pub = bytes.fromhex(wmeta['public'])
            from authority_witness_rotation import genesis as witness_genesis
            if sha(witness_genesis(registry, witness_pub)) != config['witnessGenesis']:
                raise ValueError('witness genesis pin mismatch')
            witness = WitnessClient(registry, witness_pub, transport(witness_ssh))
            dr = dr_ssh_transport('127.0.0.1', known, dr_ssh, port=port, username=initial['user'])
            last_request = None
            def request(kind, identity, bundle=b''):
                nonlocal last_request
                message = canonical(dict(kind=kind, registry=registry, nonce=secrets.token_hex(32),
                                         identity=identity, bundle=bundle.hex()))
                signature = call('sign', message=message.hex())['signature']
                last_request = canonical(dict(message=message.hex(), signature=signature))
                return decode_large(dr(last_request))
            # Encrypt signing keys to the independent custodian's RSA key.
            rsa = root / 'escrow-public.pem'
            rsa.write_text(initial['escrowPublic'])
            sealed = {}
            for role, path in (('writer', writer), ('receipt', receipt)):
                sealed[role] = subprocess.run(['/usr/bin/openssl', 'pkeyutl', '-encrypt', '-pubin',
                    '-inkey', str(rsa), '-pkeyopt', 'rsa_padding_mode:oaep', '-pkeyopt', 'rsa_oaep_md:sha256',
                    '-in', str(path)], check=True, capture_output=True).stdout.hex()
            call('escrow', **sealed)
            db = primary / 'checkpoint.sqlite'
            CheckpointStore.provision(db, registry, ZERO)
            vault = primary / 'vault'
            vault.mkdir(mode=0o700)
            server = AuthorityServer(db, registry, receipt, w, witness=witness, receipt_key=r, epochs=epochs)
            client = AuthorityClient(registry, r, lambda raw: sign(writer, raw), server.handle)
            anchor_head = ZERO
            def pin_frame(frame):
                nonlocal anchor_head
                result = call('pin', frame=frame.hex(), expected=anchor_head)
                anchor_head = result['head']
            pin_frame(witness.read_frame())
            if not call('audit-permissions')['denied']:
                raise ValueError('custodian permissions failed')
            first, second = sha(b'dr first'), sha(b'dr second')
            identities = []
            before = ZERO
            for after in (first, second):
                client.advance(before, after)
                frame = witness.read_frame()
                prior_head = anchor_head
                pin_frame(frame)
                try:
                    call('pin', frame=frame.hex(), expected=prior_head)
                except ValueError:
                    pass
                else:
                    raise ValueError('stale anchor CAS accepted')
                identity = backup(db, vault, frame, sha(frame), witness.public, registry, r, epochs)
                bundle = primary / ('bundle-' + identity)
                export_bundle(vault, identity, bundle, registry, r, epochs, witness.public)
                response = request('store', identity, bundle.read_bytes())
                if response != dict(identity=identity, bundleSHA256=sha(bundle.read_bytes())):
                    raise ValueError('off-host backup mismatch')
                identities.append(identity)
                before = after
            try:
                dr(last_request)
            except ValueError:
                pass
            else:
                raise ValueError('replayed recovery request accepted')
            forged = decode_large(last_request)
            forged['signature'] = ('00' * 64)
            try:
                dr(canonical(forged))
            except ValueError:
                pass
            else:
                raise ValueError('forged recovery signature accepted')
            print('PASS independent root escrow, latest anchor, off-host backups and replay/forgery rejection', flush=True)
            try:
                request('restore', identities[0])
            except ValueError:
                pass
            else:
                raise ValueError('stale backup accepted')
            print('PASS stale backup rejected against independent anchor', flush=True)
            call('lose-witness-key')
            try:
                witness.read()
            except ValueError:
                pass
            else:
                raise ValueError('lost witness key still usable')
            rotated = call('recover-witness')
            from authority_witness_rotation import validate_record
            new_public, _ = validate_record(bytes.fromhex(rotated['trust']), config['witnessGenesis'],
                sha(bytes.fromhex(rotated['trust'])), registry, recovery, {w, r})
            witness.public = new_public
            frame = witness.read_frame()
            pin_frame(frame)
            print('PASS witness key loss and independently authorized emergency rotation', flush=True)
            # Delete only the disposable primary tree, including all signing keys and backups.
            old_witness_pub = Path(str(witness_ssh) + '.pub').read_text().strip()
            old_dr_pub = Path(str(dr_ssh) + '.pub').read_text().strip()
            revoked = root / 'revoked-witness-ssh'
            shutil.copy2(witness_ssh, revoked)
            shutil.rmtree(primary)
            primary = root / 'replacement-primary'
            primary.mkdir(mode=0o700)
            witness_ssh, dr_ssh = primary / 'w-ssh', primary / 'dr-ssh'
            keygen(witness_ssh, True)
            keygen(dr_ssh, True)
            witness.transport = transport(witness_ssh)
            dr = dr_ssh_transport('127.0.0.1', known, dr_ssh, port=port, username=initial['user'])
            call('reissue-ssh', witnessSSH=Path(str(witness_ssh) + '.pub').read_text().strip(),
                 drSSH=Path(str(dr_ssh) + '.pub').read_text().strip())
            try:
                call('reissue-ssh', witnessSSH=old_witness_pub, drSSH=old_dr_pub)
            except ValueError:
                pass
            else:
                raise ValueError('retired SSH credentials were reintroduced')
            if witness.read() != dict(digest=second, generation=2):
                raise ValueError('reissued SSH credential failed')
            try:
                ssh_transport('127.0.0.1', known, revoked, port=port, username=initial['user'])(
                    canonical(dict(kind='read', registryID=registry, nonce=secrets.token_hex(32))))
            except ValueError:
                pass
            else:
                raise ValueError('revoked SSH credential accepted')
            revoked.unlink()
            recovered_keys = call('unseal')
            for role, expected in (('writer', w), ('receipt', r)):
                p = primary / role
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'wb') as out:
                    out.write(bytes.fromhex(recovered_keys[role]))
                if pub(p) != expected:
                    raise ValueError('escrow key mismatch')
            writer, receipt = primary / 'writer', primary / 'receipt'
            restored = request('restore', identities[-1])
            fetched = request('fetch', identities[-1])
            data = bytes.fromhex(fetched['database'])
            if sha(data) != restored['databaseSHA256']:
                raise ValueError('restored database digest mismatch')
            db = primary / 'checkpoint.sqlite'
            db.write_bytes(data)
            db.chmod(0o600)
            from authority_protected_storage import validate_database
            validate_database(db, registry, dict(digest=second, generation=2), r, epochs)
            third = sha(b'dr takeover')
            takeover = primary / 'takeover.json'
            takeover.write_bytes(canonical(dict(trust=str(trustpath), genesis=genesis, writer=str(writer),
                receipt=str(receipt), writerPublic=w.hex(), receiptPublic=r.hex(), database=str(db),
                witnessPublic=new_public.hex(), knownHosts=str(known), sshKey=str(witness_ssh),
                port=port, user=initial['user'], before=second, generation=2, after=third)))
            out = subprocess.run([os.sys.executable, '-I', '-B',
                str(Path(__file__).with_name('authority_dr_takeover.py')), str(takeover)],
                check=True, capture_output=True).stdout
            if decode(out) != dict(digest=third, generation=3):
                raise ValueError('fresh process takeover failed')
            pin_frame(witness.read_frame())
            print('PASS primary loss, escrow recovery, remote restore and new primary takeover', flush=True)
            report = dict(localHost=local_id, remoteHost=remote_id, registry=registry,
                recoveryPublic=recovery.hex(), witnessGenesis=config['witnessGenesis'],
                witnessPublic=new_public.hex(), backupIdentities=identities,
                restoredDatabaseSHA256=sha(data), finalDigest=third, finalGeneration=3,
                staleRejected=True, primaryLossRecovered=True, witnessKeyLossRecovered=True,
                transport='pinned SSH forced commands', scope='isolated disposable hosts and custody')
            (evidence / 'operational-report.json').write_bytes(canonical(report))
    finally:
        if tunnel is not None:
            tunnel.stdin.close()
            tunnel.wait()
        if control is not None:
            try:
                control.stdin.write(b'{"action":"close"}\n')
                control.stdin.flush()
                control.stdout.readline()
            except BrokenPipeError:
                pass
            control.stdin.close()
            control.wait()
        remote('sudo -n rm -rf -- ' + stage)


if __name__ == '__main__':
    main()
