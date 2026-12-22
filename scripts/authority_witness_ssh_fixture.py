"""Privileged, disposable SSH witness acceptance on an isolated loopback sshd.

Run on a test host only. Creates and removes a temporary system UID and /run
state. Never changes the host sshd configuration or starts a system service.
"""
import os
from pathlib import Path
import pwd
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_checkpoint_store import CheckpointStore
from authority_deployment import stage
from authority_trust_rotation import provision
from authority_witness import WitnessClient
from authority_witness_journal import WitnessJournal, public_key, rotation_validator
from authority_witness_rotation import genesis, proposal
from rollback_authority import ZERO, sha, sign, transition
from source_provenance import canonical


def run(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, **kw)


def main():
    if os.geteuid() != 0:
        raise ValueError('isolated host root required')
    source = Path(__file__).resolve().parent
    name = 'l7w' + secrets.token_hex(4)
    proc = None
    created = False
    with tempfile.TemporaryDirectory(prefix='l7-witness-', dir='/run') as tmp:
        root = Path(tmp)
        root.chmod(0o755)
        try:
            run('/usr/sbin/useradd', '--system', '--no-create-home', '--gid', 'nogroup',
                '--home-dir', '/run', '--shell', '/bin/sh', name)
            created = True
            # OpenSSH without PAM rejects locked accounts even for public keys.
            # Password authentication remains disabled on the isolated listener.
            hashed = run('/usr/bin/openssl', 'passwd', '-6', '-stdin',
                         input=secrets.token_hex(48).encode()).stdout.decode().strip()
            run('/usr/sbin/usermod', '--password', hashed, name)
            uid, gid = pwd.getpwnam(name).pw_uid, pwd.getpwnam(name).pw_gid
            client = pwd.getpwnam('louis')
            def as_uid(user):
                def drop():
                    os.setgroups([])
                    os.setgid(user.pw_gid)
                    os.setuid(user.pw_uid)
                return drop
            code = root / 'code'
            manifest = stage(source, code)
            code.chmod(0o755)
            for f in code.iterdir():
                f.chmod(0o644)
            def key(name):
                path = root / name
                run('/usr/bin/openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(path))
                path.chmod(0o600)
                return path
            writer, receipt, recovery, old, new = [key(n) for n in ('writer', 'receipt', 'recovery', 'old', 'new')]
            registry = sha(os.urandom(32))
            trust = root / 'authority-trust'
            pin = provision(trust, registry, public_key(writer), public_key(receipt), public_key(recovery))
            trust.chmod(0o644)
            state = root / 'state'
            state.mkdir(mode=0o700)
            db = state / 'checkpoint.sqlite'
            CheckpointStore.provision(db, registry, ZERO)
            jr = state / 'journal'
            jr.mkdir(mode=0o700)
            initial = genesis(registry, public_key(old))
            WitnessJournal(jr).initialize(initial, old.read_bytes())
            for p in [state, *state.rglob('*')]:
                os.chown(p, uid, gid)
            cfg = dict(database=str(db), trustFile=str(trust), genesisPin=pin, headPin=pin,
                       privateKey='', publicKey=public_key(old).hex(), minimumAnchor=dict(digest=ZERO, generation=0),
                       deploymentManifest=__import__('json').loads(manifest), deploymentPin=sha(manifest),
                       witnessTrustFile=str(trust), witnessGenesisPin=sha(initial),
                       witnessHeadPin=sha(initial), journalRoot=str(jr))
            config = root / 'config'
            config.write_bytes(canonical(cfg))
            config.chmod(0o644)
            hostkey, clientkey = root / 'hostkey', root / 'clientkey'
            for p in (hostkey, clientkey):
                run('/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(p))
            os.chown(clientkey, client.pw_uid, client.pw_gid)
            auth = root / 'authorized_keys'
            auth.write_text('restrict ' + Path(str(clientkey) + '.pub').read_text())
            auth.chmod(0o644)
            with socket.socket() as s:
                s.bind(('127.0.0.1', 0))
                port = s.getsockname()[1]
            known = root / 'known_hosts'
            known.write_text('[127.0.0.1]:' + str(port) + ' ' + Path(str(hostkey) + '.pub').read_text())
            known.chmod(0o644)
            sshcfg = root / 'sshd_config'
            sshcfg.write_text(f"""Port {port}
ListenAddress 127.0.0.1
HostKey {hostkey}
PidFile {root}/sshd.pid
AuthorizedKeysFile {auth}
AllowUsers {name}
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
PermitRootLogin no
PermitTTY no
AllowTcpForwarding no
X11Forwarding no
ForceCommand /usr/bin/python3 -I -B {code}/authority_witness_service.py {config}
LogLevel VERBOSE
""")
            run('/usr/sbin/sshd', '-t', '-f', str(sshcfg))
            proc = subprocess.Popen(['/usr/sbin/sshd', '-D', '-e', '-f', str(sshcfg)],
                                    stderr=subprocess.PIPE, stdout=subprocess.DEVNULL)
            while True:
                line = proc.stderr.readline()
                if not line:
                    raise RuntimeError('isolated sshd failed to start')
                if b'Server listening on' in line:
                    break
            args = ['/usr/bin/ssh', '-T', '-F', '/dev/null', '-p', str(port),
                    '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                    '-o', 'IdentitiesOnly=yes', '-o', 'UserKnownHostsFile=' + str(known),
                    '-o', 'GlobalKnownHostsFile=/dev/null', '-i', str(clientkey),
                    name + '@127.0.0.1', 'id']
            def forced_command_probe(raw):
                p = subprocess.run(args, input=raw, capture_output=True, preexec_fn=as_uid(client))
                if p.returncode:
                    raise ValueError('forced command rejected: ' + p.stderr.decode(errors='replace')[-600:])
                return p.stdout
            # Exercise the production transport as the separate client UID.
            program = ("import sys; sys.path.insert(0, sys.argv[1]); "
                       "from authority_witness import ssh_transport; "
                       "sys.stdout.buffer.write(ssh_transport('127.0.0.1', sys.argv[2], sys.argv[3], "
                       "port=int(sys.argv[4]), username=sys.argv[5])(sys.stdin.buffer.read()))")
            def transport(raw):
                p = subprocess.run(['/usr/bin/python3', '-I', '-B', '-c', program, str(code),
                                    str(known), str(clientkey), str(port), name],
                                   input=raw, capture_output=True, preexec_fn=as_uid(client))
                if p.returncode:
                    raise ValueError('production transport rejected: ' + p.stderr.decode(errors='replace')[-600:])
                return p.stdout
            for path, mode in ((jr / ('generation-' + sha(initial)) / 'private.pem', 'rb'),
                               (db, 'r+b')):
                denied = subprocess.run(['/usr/bin/python3', '-I', '-B', '-c',
                    'import sys; open(sys.argv[1],sys.argv[2])', str(path), mode],
                    capture_output=True, preexec_fn=as_uid(client))
                if denied.returncode == 0 or b'PermissionError' not in denied.stderr:
                    raise ValueError('cross-UID access was not denied')
            print('PASS independent UID private key and checkpoint isolation', flush=True)
            from authority_witness import anchor
            probe_nonce = secrets.token_hex(32)
            probe = canonical(dict(kind='read', registryID=registry, nonce=probe_nonce))
            assert anchor(forced_command_probe(probe), public_key(old), registry, probe_nonce) == dict(digest=ZERO, generation=0)
            witness = WitnessClient(registry, public_key(old), transport)
            assert witness.read() == dict(digest=ZERO, generation=0)
            print('PASS forced-command SSH and pinned host key; requested id was ignored', flush=True)
            after = sha(b'isolated witness SSH checkpoint')
            msg = transition(registry, ZERO, after)
            witness.observe(msg, sign(receipt, msg))
            assert witness.read() == dict(digest=after, generation=1)
            try:
                witness.observe(msg, sign(receipt, msg))
            except ValueError:
                pass
            else:
                raise ValueError('replay accepted')
            print('PASS signed transition and replay rejection', flush=True)
            from rollback_authority import decode
            record = decode(initial)
            rotation = proposal(registry, 0, sha(initial), public_key(old), public_key(new), 1, after)
            record['rotations'].append(dict(new=public_key(new).hex(), generation=1, digest=after,
                emergency=False, oldSignature=sign(old, rotation).hex(), newSignature=sign(new, rotation).hex(),
                recoverySignature=sign(recovery, rotation).hex()))
            updated = canonical(record)
            validator = rotation_validator(registry, sha(initial), public_key(recovery),
                                           {public_key(writer), public_key(receipt)}, db)
            private = new.read_bytes()
            child = os.fork()
            if child == 0:
                try:
                    os.setgroups([])
                    os.setgid(gid)
                    os.setuid(uid)
                    WitnessJournal(jr).rotate(sha(initial), updated, private, validator,
                        lambda point: os._exit(73) if point == 'committed' else None)
                finally:
                    os._exit(74)
            assert os.WEXITSTATUS(os.waitpid(child, 0)[1]) == 73
            witness.public = public_key(new)
            assert witness.read() == dict(digest=after, generation=1)
            assert not (jr / ('generation-' + sha(initial)) / 'private.pem').exists()
            print('PASS Ed25519 rotation, post-commit crash recovery, old key retirement', flush=True)
        finally:
            if proc is not None:
                proc.terminate()
                proc.wait()
                proc.stderr.close()
            if created:
                run('/usr/sbin/userdel', name)
    print('PASS isolated sshd, UID and temporary state cleanup', flush=True)


if __name__ == '__main__':
    main()
