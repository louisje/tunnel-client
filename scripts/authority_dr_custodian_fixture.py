"""Root-only transient custodian for the two-host DR drill. Never a service."""
import json
import base64
import fcntl
from contextlib import contextmanager
import os
from pathlib import Path
import pwd
import secrets
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from authority_backup_vault import historical_anchor, sync_dir, write_file
from authority_anchor_custody import update_anchor
from authority_ssh_custody import update_keys
from authority_checkpoint_store import CheckpointStore
from authority_deployment import stage
from authority_dr_service import decode_large
from authority_protected_storage import validate_database
from authority_witness import anchor, signed
from authority_witness_journal import WitnessJournal, public_key, rotation_validator
from authority_witness_rotation import genesis, proposal, validate_record
from authority_trust_rotation import validate, key
from rollback_authority import ZERO, decode, sha, sign
from source_provenance import canonical


def run(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, **kw).stdout


def main():
    if os.geteuid() != 0:
        raise ValueError('root required')
    root = Path(tempfile.mkdtemp(prefix='l7-dr-', dir='/var/lib'))
    root.chmod(0o755)
    name = 'l7dr' + secrets.token_hex(4)
    created, daemon = False, None
    try:
        run('/usr/sbin/useradd', '--system', '--no-create-home', '--gid', 'nogroup',
            '--home-dir', '/run', '--shell', '/bin/sh', name)
        created = True
        hashed = run('/usr/bin/openssl', 'passwd', '-6', '-stdin', input=secrets.token_hex(48).encode()).decode().strip()
        run('/usr/sbin/usermod', '--password', hashed, name)
        uid, gid = pwd.getpwnam(name).pw_uid, pwd.getpwnam(name).pw_gid
        custody = root / 'custody'
        custody.mkdir(mode=0o700)
        def gen(path, algorithm):
            args = ['/usr/bin/openssl', 'genpkey', '-algorithm', algorithm, '-out', str(path)]
            if algorithm == 'RSA':
                args += ['-pkeyopt', 'rsa_keygen_bits:3072']
            run(*args)
            path.chmod(0o600)
        recovery, rsa = custody / 'recovery.pem', custody / 'escrow.pem'
        gen(recovery, 'ED25519')
        gen(rsa, 'RSA')
        rsa_public = run('/usr/bin/openssl', 'pkey', '-in', str(rsa), '-pubout')
        host = root / 'host'
        run('/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(host))
        def reply(value):
            sys.stdout.buffer.write(json.dumps(value, separators=(',', ':')).encode() + b'\n')
            sys.stdout.buffer.flush()
        reply(dict(recovery=public_key(recovery).hex(), escrowPublic=rsa_public.decode(),
                   hostPublic=Path(str(host) + '.pub').read_text().strip(), user=name))
        cfg = None
        @contextmanager
        def root_lease(state):
            fd = os.open(state / 'journal' / 'lease', os.O_RDWR | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)
        def current_material(state):
            journal = state / 'journal'
            identity = decode((journal / 'active').read_bytes())['generation']
            return identity, (journal / ('generation-' + identity) / 'trust').read_bytes()
        ssh_head = ZERO
        def install_auth(witness_key, dr_key):
            nonlocal ssh_head
            code = root / 'code'
            commands = dict(witness='/usr/bin/python3 -I -B ' + str(code / 'authority_witness_service.py') + ' ' + str(root / 'w-config'),
                            recovery='/usr/bin/python3 -I -B ' + str(code / 'authority_dr_service.py') + ' ' + str(root / 'dr-config'))
            ssh_head = update_keys(root / 'authorized_keys', ssh_head,
                                   dict(witness=witness_key, recovery=dr_key), commands)
        def drop():
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
        for line in sys.stdin.buffer:
            try:
                req = json.loads(line)
                action = req['action']
                if action == 'configure':
                    if cfg is not None:
                        raise ValueError('already configured')
                    trust = bytes.fromhex(req['trust'])
                    registry, _ = validate(trust, req['genesis'], req['genesis'])
                    record = decode(trust)
                    trust_path = root / 'trust'
                    trust_path.write_bytes(trust)
                    trust_path.chmod(0o644)
                    state = root / 'state'
                    state.mkdir(mode=0o700)
                    db = state / 'witness.sqlite'
                    CheckpointStore.provision(db, registry, ZERO)
                    jr = state / 'journal'
                    jr.mkdir(mode=0o700)
                    old = custody / 'initial.pem'
                    gen(old, 'ED25519')
                    initial = genesis(registry, public_key(old))
                    WitnessJournal(jr).initialize(initial, old.read_bytes())
                    old.unlink()
                    for sub in ('vault', 'requests'):
                        (state / sub).mkdir(mode=0o700)
                    for p in [state, *state.rglob('*')]:
                        os.chown(p, uid, gid)
                    code = root / 'code'
                    manifest = stage(Path(__file__).resolve().parent, code)
                    code.chmod(0o755)
                    for p in code.iterdir():
                        p.chmod(0o644)
                    manifest_obj = json.loads(manifest)
                    common = dict(manifest=manifest_obj, manifestPin=sha(manifest), trust=str(trust_path),
                                  genesis=req['genesis'], state=str(state), witnessGenesis=sha(initial),
                                  anchor=str(root / 'anchor'))
                    drcfg = root / 'dr-config'
                    drcfg.write_bytes(canonical(common))
                    drcfg.chmod(0o644)
                    wc = root / 'w-config'
                    wc.write_bytes(canonical(dict(database=str(db), trustFile=str(trust_path),
                        genesisPin=req['genesis'], headPin=req['genesis'], privateKey='', publicKey='',
                        minimumAnchor=dict(digest=ZERO, generation=0), deploymentManifest=manifest_obj,
                        deploymentPin=sha(manifest), witnessTrustFile=str(trust_path),
                        witnessGenesisPin=sha(initial), witnessHeadPin=sha(initial), journalRoot=str(jr))))
                    wc.chmod(0o644)
                    install_auth(req['witnessSSH'], req['drSSH'])
                    auth = root / 'authorized_keys'
                    port = req['port']
                    conf = root / 'sshd-config'
                    conf.write_text(f"""Port {port}
ListenAddress 127.0.0.1
HostKey {host}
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
""")
                    run('/usr/sbin/sshd', '-t', '-f', str(conf))
                    daemon = subprocess.Popen(['/usr/sbin/sshd', '-D', '-e', '-f', str(conf)],
                        stderr=subprocess.PIPE, stdout=subprocess.DEVNULL)
                    while True:
                        msg = daemon.stderr.readline()
                        if not msg:
                            raise RuntimeError('isolated sshd failed')
                        if b'Server listening on' in msg:
                            break
                    cfg = (registry, record, state, sha(initial))
                    result = dict(witnessGenesis=sha(initial))
                elif action == 'reissue-ssh':
                    if cfg is None:
                        raise ValueError('not configured')
                    install_auth(req['witnessSSH'], req['drSSH'])
                    result = dict(reissued=True)
                elif action == 'witness-public':
                    registry, record, state, genesis_pin = cfg
                    with root_lease(state):
                        _, trust = current_material(state)
                    result = dict(public=decode(trust)['public'])
                elif action == 'sign':
                    if cfg is None:
                        raise ValueError('not configured')
                    message = bytes.fromhex(req['message'])
                    payload = decode_large(message)
                    if (set(payload) != {'kind', 'registry', 'nonce', 'identity', 'bundle'}
                            or payload['registry'] != cfg[0] or payload['kind'] not in ('store', 'restore', 'fetch')):
                        raise ValueError('invalid authorization')
                    result = dict(signature=sign(recovery, message).hex())
                elif action == 'pin':
                    registry, record, state, genesis_pin = cfg
                    recovery_pub = public_key(recovery)
                    forbidden = {key(record['writer']), key(record['receipt'])}
                    with root_lease(state):
                        _, trust = current_material(state)
                        pub, epochs = validate_record(trust, genesis_pin, sha(trust), registry, recovery_pub, forbidden)
                        frame = bytes.fromhex(req['frame'])
                        head = update_anchor(root / 'anchor', req['expected'], frame, pub, registry, epochs,
                                             state / 'witness.sqlite')
                    result = dict(head=head)
                elif action == 'audit-permissions':
                    registry, record, state, genesis_pin = cfg
                    def denied():
                        drop()
                        for p, mode in ((custody / 'recovery.pem', 'rb'), (custody / 'escrow.pem', 'rb'),
                                        (custody / 'writer.sealed', 'rb'), (root / 'anchor', 'r+b')):
                            try:
                                with open(p, mode):
                                    pass
                            except PermissionError:
                                continue
                            os._exit(1)
                        os._exit(0)
                    child = os.fork()
                    if child == 0:
                        denied()
                    status = os.waitpid(child, 0)[1]
                    if not os.WIFEXITED(status) or os.WEXITSTATUS(status):
                        raise ValueError('witness UID crossed custodian boundary')
                    result = dict(denied=True)
                elif action == 'escrow':
                    for role in ('writer', 'receipt'):
                        write_file(custody / (role + '.sealed'), bytes.fromhex(req[role]))
                    sync_dir(custody)
                    result = dict(stored=True)
                elif action == 'unseal':
                    result = {}
                    for role in ('writer', 'receipt'):
                        data = run('/usr/bin/openssl', 'pkeyutl', '-decrypt', '-inkey', str(rsa),
                            '-pkeyopt', 'rsa_padding_mode:oaep', '-pkeyopt', 'rsa_oaep_md:sha256',
                            '-in', str(custody / (role + '.sealed')))
                        result[role] = data.hex()
                elif action == 'lose-witness-key':
                    registry, record, state, genesis_pin = cfg
                    with root_lease(state):
                        old, _ = current_material(state)
                        (state / 'journal' / ('generation-' + old) / 'private.pem').unlink()
                    result = dict(lost=True)
                elif action == 'recover-witness':
                    registry, record, state, genesis_pin = cfg
                    forbidden = {key(record['writer']), key(record['receipt'])}
                    with root_lease(state):
                        old, trust = current_material(state)
                        current, _ = validate_record(trust, genesis_pin, old, registry, public_key(recovery), forbidden)
                    newfile = custody / 'replacement.pem'
                    gen(newfile, 'ED25519')
                    new = public_key(newfile)
                    import sqlite3
                    with sqlite3.connect(str(state / 'witness.sqlite')) as db:
                        digest, generation = db.execute('SELECT digest,generation FROM state WHERE id=?', (registry,)).fetchone()
                    r = decode(trust)
                    msg = proposal(registry, len(r['rotations']), old, current, new, generation, digest, True)
                    r['rotations'].append(dict(new=new.hex(), generation=generation, digest=digest, emergency=True,
                        oldSignature='', newSignature=sign(newfile, msg).hex(), recoverySignature=sign(recovery, msg).hex()))
                    updated, private = canonical(r), newfile.read_bytes()
                    validator = rotation_validator(registry, genesis_pin, public_key(recovery), forbidden, state / 'witness.sqlite')
                    child = os.fork()
                    if child == 0:
                        try:
                            drop()
                            WitnessJournal(state / 'journal').rotate(old, updated, private, validator)
                        except BaseException:
                            os._exit(1)
                        os._exit(0)
                    status = os.waitpid(child, 0)[1]
                    if not os.WIFEXITED(status) or os.WEXITSTATUS(status):
                        raise ValueError('rotation failed')
                    newfile.unlink()
                    with root_lease(state):
                        if current_material(state)[0] != sha(updated):
                            raise ValueError('rotation did not commit')
                    result = dict(public=new.hex(), trust=updated.hex())
                elif action == 'close':
                    reply(dict(closed=True))
                    break
                else:
                    raise ValueError('unknown action')
                reply(dict(ok=result))
            except Exception as e:
                reply(dict(error=type(e).__name__ + ': ' + str(e)))
    finally:
        if daemon is not None:
            daemon.terminate()
            daemon.wait()
            daemon.stderr.close()
        if created:
            run('/usr/sbin/userdel', name)
        shutil.rmtree(root)


if __name__ == '__main__':
    main()
