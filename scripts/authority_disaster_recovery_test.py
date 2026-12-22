"""Local cryptographic and fault fixtures. These do not establish off-host custody."""
import errno
import json
import sys
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from authority_backup_vault import backup, restore, retire_backups, verify_backup, export_bundle, import_bundle
from authority_checkpoint_store import CheckpointStore
from authority_trust_rotation import provision, recovery_proposal, rotate, receipt_epochs
from authority_witness import Witness, WitnessClient, sync_witness
from rollback_authority import AuthorityClient, AuthorityServer, ZERO, sha, sign
from source_provenance import canonical


class DisasterRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        def keys(name):
            path = self.root / (name + '.pem')
            subprocess.run(['/usr/bin/openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(path)],
                           check=True, capture_output=True)
            der = subprocess.run(['/usr/bin/openssl', 'pkey', '-in', str(path), '-pubout', '-outform', 'DER'],
                                 check=True, capture_output=True).stdout
            return path, der[-32:]
        self.keys = keys
        self.writer, self.w = keys('writer')
        self.receipt, self.r = keys('receipt')
        self.recovery, self.k = keys('recovery')
        self.witness_private, self.p = keys('witness')
        self.registry = sha(b'disaster fixture')
        self.local = self.root / 'local'
        self.remote = self.root / 'remote'
        self.vault = self.root / 'vault'
        for d in (self.local, self.remote, self.vault):
            d.mkdir(mode=0o700)
        self.db = self.local / 'checkpoint.sqlite'
        self.wdb = self.remote / 'checkpoint.sqlite'
        self.trust = self.local / 'trust.json'
        CheckpointStore.provision(self.db, self.registry, ZERO)
        CheckpointStore.provision(self.wdb, self.registry, ZERO)
        self.gen = provision(self.trust, self.registry, self.w, self.r, self.k)
        self.epochs = receipt_epochs(self.trust.read_bytes(), self.gen, self.gen)
        self.witness = Witness(self.wdb, self.trust.read_bytes(), self.gen, self.gen,
                               self.witness_private, self.p)
        self.client = WitnessClient(self.registry, self.p, self.witness.handle)
        self.server = AuthorityServer(self.db, self.registry, self.receipt, self.w,
                                      witness=self.client, receipt_key=self.r, epochs=self.epochs)
        self.api = AuthorityClient(self.registry, self.r, lambda raw: sign(self.writer, raw), self.server.handle)

    def frame(self):
        raw = canonical(dict(kind='read', registryID=self.registry, nonce=sha(os.urandom(32))))
        return self.witness.handle(raw)

    def save(self, frame, **kwargs):
        return backup(self.db, self.vault, frame, sha(frame), self.p, self.registry, self.r, self.epochs, **kwargs)

    def test_lost_reply_restart_and_remote_unavailable(self):
        first, second = sha(b'first'), sha(b'second')
        original = self.client.transport
        def lost_reply(raw):
            result = original(raw)
            if b'"observe"' in raw:
                raise OSError('lost reply after remote commit')
            return result
        self.client.transport = lost_reply
        with self.assertRaises(OSError):
            self.api.advance(ZERO, first)
        self.client.transport = original
        self.assertEqual(self.client.read(), dict(digest=first, generation=1))
        self.assertEqual(self.api.read(), first)
        self.client.transport = lambda raw: (_ for _ in ()).throw(OSError('offline'))
        with self.assertRaises(OSError):
            self.api.advance(first, second)
        self.client.transport = original
        self.api.advance(first, second)
        self.assertEqual(self.client.read()['digest'], second)

    def test_local_commit_before_witness_failure_reconciles(self):
        first = sha(b'first')
        original = self.client.transport
        def fail_observe(raw):
            if b'"observe"' in raw:
                raise OSError('witness offline before commit')
            return original(raw)
        self.client.transport = fail_observe
        with self.assertRaises(OSError):
            self.api.advance(ZERO, first)
        self.client.transport = original
        self.assertEqual(self.client.read()['generation'], 0)
        sync_witness(self.db, self.registry, self.r, self.epochs, self.client)
        self.assertEqual(self.client.read()['digest'], first)

    def test_backup_retention_corruption_capacity_and_restore(self):
        a, b, c = (sha(x) for x in (b'a', b'b', b'c'))
        self.api.advance(ZERO, a)
        frame_a = self.frame()
        id_a = self.save(frame_a)
        self.api.advance(a, b)
        frame_b = self.frame()
        id_b = self.save(frame_b)
        self.api.advance(b, c)
        frame_c = self.frame()
        with self.assertRaisesRegex(ValueError, 'capacity'):
            self.save(frame_c, max_backups=2)
        id_c = self.save(frame_c)
        retire_backups(self.vault, {id_b, id_c}, self.registry, self.r, self.epochs, self.p)
        self.assertFalse((self.vault / id_a).exists())
        target = self.local / 'recovered.sqlite'
        with self.assertRaisesRegex(ValueError, 'stale'):
            restore(target, self.vault, id_b, frame_c, sha(frame_c), self.p, self.registry, self.r, self.epochs)
        restore(target, self.vault, id_c, frame_c, sha(frame_c), self.p, self.registry, self.r, self.epochs)
        self.assertEqual(target.read_bytes(), self.db.read_bytes())
        obj = self.vault / id_c / 'checkpoint.sqlite'
        obj.write_bytes(b'corrupt')
        before = target.read_bytes()
        with self.assertRaisesRegex(ValueError, 'digest'):
            restore(target, self.vault, id_c, frame_c, sha(frame_c), self.p, self.registry, self.r, self.epochs)
        self.assertEqual(target.read_bytes(), before)
        with self.assertRaises(ValueError):
            retire_backups(self.vault, {id_b, id_c}, self.registry, self.r, self.epochs, self.p)

    def test_portable_bundle_and_independent_anchor_floor(self):
        first = sha(b'first')
        self.api.advance(ZERO, first)
        frame = self.frame()
        identity = self.save(frame)
        bundle = self.root / 'backup.bundle'
        export_bundle(self.vault, identity, bundle, self.registry, self.r, self.epochs, self.p)
        other = self.root / 'other-host-vault'
        other.mkdir(mode=0o700)
        import_bundle(bundle, other, identity, self.registry, self.r, self.epochs, self.p)
        target = self.local / 'restored.sqlite'
        restore(target, other, identity, frame, sha(frame), self.p, self.registry, self.r, self.epochs)
        self.assertEqual(target.read_bytes(), self.db.read_bytes())
        bundle.write_bytes(bundle.read_bytes()[:-1] + b'!')
        with self.assertRaises(ValueError):
            import_bundle(bundle, other, identity, self.registry, self.r, self.epochs, self.p)
        self.witness.minimum_anchor = dict(digest=sha(b'wrong'), generation=1)
        with self.assertRaisesRegex(ValueError, 'anchor'):
            self.frame()

    def test_rollback_and_forged_anchor_rejected(self):
        stale = self.local / 'stale.sqlite'
        shutil.copy2(self.db, stale)
        self.api.advance(ZERO, sha(b'first'))
        shutil.copyfile(stale, self.db)
        with self.assertRaises(ValueError):
            self.api.read()
        frame = self.frame()
        with self.assertRaisesRegex(ValueError, 'pin'):
            backup(stale, self.vault, frame, sha(b'wrong'), self.p, self.registry, self.r, self.epochs)

    def test_lost_receipt_key_emergency_rotation(self):
        first = sha(b'first')
        self.api.advance(ZERO, first)
        replacement, public = self.keys('replacement')
        frame = self.frame()
        msg = recovery_proposal(self.registry, 0, 'receipt', self.r.hex(), public.hex(), 1, first, self.gen)
        kwargs = dict(emergency=True, witness_frame=frame, witness_pin=sha(frame), witness_key=self.p)
        with self.assertRaises(ValueError):
            rotate(self.trust, self.db, self.registry, self.gen, self.gen, 'receipt', public,
                   sign(self.writer, msg), sign(replacement, msg), **kwargs)
        self.receipt.unlink()
        head = rotate(self.trust, self.db, self.registry, self.gen, self.gen, 'receipt', public,
                      sign(self.recovery, msg), sign(replacement, msg), **kwargs)
        trust = self.trust.read_bytes()
        epochs = receipt_epochs(trust, self.gen, head)
        self.witness = Witness(self.wdb, trust, self.gen, head, self.witness_private, self.p)
        self.client.transport = self.witness.handle
        server = AuthorityServer(self.db, self.registry, replacement, self.w, witness=self.client,
                                 receipt_key=public, epochs=epochs)
        api = AuthorityClient(self.registry, public, lambda raw: sign(self.writer, raw), server.handle)
        api.advance(first, sha(b'second'))
        self.assertEqual(self.client.read()['generation'], 2)

    def test_independent_exec_witness_cas_and_crash(self):
        config = self.remote / 'worker.json'
        config.write_bytes(canonical(dict(db=str(self.wdb), trust=str(self.trust),
            genesis=self.gen, head=self.gen, private=str(self.witness_private), public=self.p.hex())))
        from rollback_authority import transition
        raw_a, raw_b = (transition(self.registry, ZERO, sha(x)) for x in (b'a', b'b'))
        requests = [canonical(dict(kind='observe', transition=r.hex(), signature=sign(self.receipt, r).hex()))
                    for r in (raw_a, raw_b)]
        def start(crash=False):
            proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker',
                                     str(config), str(int(crash))], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(proc.stdout.readline(), b'READY\n')
            return proc
        def finish(proc, request):
            return proc.communicate(request)
        first, second = start(), start()
        for proc, request in zip((first, second), requests):
            proc.stdin.write(request)
            proc.stdin.flush()
        results = [proc.communicate() for proc in (first, second)]
        self.assertEqual(sum(proc.returncode == 0 for proc in (first, second)), 1, repr(results))
        self.assertEqual(self.client.read()['generation'], 1)
        head = self.client.read()['digest']
        raw = transition(self.registry, head, sha(b'after crash'))
        request = canonical(dict(kind='observe', transition=raw.hex(), signature=sign(self.receipt, raw).hex()))
        child = start(True)
        finish(child, request)
        self.assertEqual(child.returncode, 73)
        self.assertEqual(self.client.read(), dict(digest=sha(b'after crash'), generation=2))
        retry = start()
        finish(retry, request)
        self.assertNotEqual(retry.returncode, 0)

    def test_witness_rotation_and_lost_key_recovery(self):
        from authority_witness_rotation import genesis, proposal, prepare, validate_record
        first = sha(b'first')
        self.api.advance(ZERO, first)
        archived = self.save(self.frame())
        new_private, new_public = self.keys('new-witness')
        raw = genesis(self.registry, self.p)
        genesis_pin = sha(raw)
        msg = proposal(self.registry, 0, genesis_pin, self.p, new_public, 1, first)
        args = (raw, genesis_pin, genesis_pin, self.registry, self.k, {self.w, self.r}, self.wdb, new_public)
        with self.assertRaises(ValueError):
            prepare(*args, sign(self.witness_private, msg), sign(new_private, msg), sign(self.writer, msg))
        updated = prepare(*args, sign(self.witness_private, msg), sign(new_private, msg), sign(self.recovery, msg))
        head = sha(updated)
        current, epochs = validate_record(updated, genesis_pin, head, self.registry, self.k, {self.w, self.r})
        self.assertEqual(current, new_public)
        with self.assertRaises(ValueError):
            validate_record(raw, genesis_pin, head, self.registry, self.k, {self.w, self.r})
        self.witness_private.unlink()
        self.witness = Witness(self.wdb, self.trust.read_bytes(), self.gen, self.gen, new_private,
                               new_public, witness_epochs=epochs)
        self.client.public, self.client.transport = new_public, self.witness.handle
        fresh = self.frame()
        target = self.local / 'rotated-restore.sqlite'
        with self.assertRaises(ValueError):
            restore(target, self.vault, archived, fresh, sha(fresh), new_public, self.registry, self.r, self.epochs)
        restore(target, self.vault, archived, fresh, sha(fresh), new_public, self.registry, self.r, self.epochs,
                witness_epochs=epochs)
        self.assertEqual(target.read_bytes(), self.db.read_bytes())
        second = sha(b'second')
        self.api.advance(first, second)
        msg = proposal(self.registry, 1, head, new_public, self.p, 2, second, emergency=True)
        with self.assertRaisesRegex(ValueError, 'retired'):
            prepare(updated, genesis_pin, head, self.registry, self.k, {self.w, self.r}, self.wdb,
                    self.p, b'', b'', b'', emergency=True)
        recovered_private, recovered_public = self.keys('recovered-witness')
        msg = proposal(self.registry, 1, head, new_public, recovered_public, 2, second, emergency=True)
        recovered = prepare(updated, genesis_pin, head, self.registry, self.k, {self.w, self.r}, self.wdb,
                            recovered_public, b'', sign(recovered_private, msg), sign(self.recovery, msg),
                            emergency=True)
        _, epochs = validate_record(recovered, genesis_pin, sha(recovered), self.registry, self.k, {self.w, self.r})
        new_private.unlink()
        self.witness = Witness(self.wdb, self.trust.read_bytes(), self.gen, self.gen, recovered_private,
                               recovered_public, witness_epochs=epochs)
        self.client.public, self.client.transport = recovered_public, self.witness.handle
        third = sha(b'third')
        self.api.advance(second, third)
        self.assertEqual(self.client.read()['generation'], 3)
        # A fresh process must verify the old and new witness receipt epochs.
        config = self.remote / 'restart.json'
        config.write_bytes(canonical(dict(db=str(self.wdb), trust=str(self.trust),
            genesis=self.gen, head=self.gen, private=str(recovered_private), public=recovered_public.hex(),
            epochs=[(g, d, k.hex()) for g, d, k in epochs])))
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker', str(config), '0'],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.stdout.readline(), b'READY\n')
        nonce = sha(b'restart nonce')
        response, error = proc.communicate(canonical(dict(kind='read', registryID=self.registry, nonce=nonce)))
        self.assertEqual(proc.returncode, 0, error)
        from authority_witness import anchor
        self.assertEqual(anchor(response, recovered_public, self.registry, nonce), dict(digest=third, generation=3))
        with self.assertRaises(ValueError):
            anchor(response, new_public, self.registry, nonce)

    def test_witness_rotation_rejects_moved_checkpoint(self):
        from authority_witness_rotation import genesis, proposal, prepare, validate_record
        private, public = self.keys('next-witness')
        raw = genesis(self.registry, self.p)
        pin = sha(raw)
        msg = proposal(self.registry, 0, pin, self.p, public, 0, ZERO)
        updated = prepare(raw, pin, pin, self.registry, self.k, {self.w, self.r}, self.wdb, public,
                          sign(self.witness_private, msg), sign(private, msg), sign(self.recovery, msg))
        _, epochs = validate_record(updated, pin, sha(updated), self.registry, self.k, {self.w, self.r})
        # A transition after preparation makes the old-key checkpoint incompatible.
        self.api.advance(ZERO, sha(b'concurrent transition'))
        witness = Witness(self.wdb, self.trust.read_bytes(), self.gen, self.gen, private, public,
                          witness_epochs=epochs)
        with self.assertRaises(ValueError):
            witness.handle(canonical(dict(kind='read', registryID=self.registry, nonce=sha(b'nonce'))))

    def test_transport_bounds_and_failure(self):
        from authority_witness import ssh_transport
        executable = self.root / 'ssh-fixture'
        executable.write_text('#!/usr/bin/python3\nimport sys\nsys.stdout.buffer.write(sys.stdin.buffer.read())\n')
        executable.chmod(0o700)
        transport = ssh_transport('witness.example', self.root / 'known_hosts', self.root / 'identity', str(executable))
        self.assertEqual(transport(b'hello'), b'hello')
        executable.write_text('#!/usr/bin/python3\nimport sys\nsys.stdin.buffer.read()\nsys.stdout.buffer.write(b"x"*16385)\n')
        with self.assertRaisesRegex(ValueError, 'too large'):
            transport(b'hello')
        executable.write_text('#!/usr/bin/python3\nimport sys\nsys.stdin.buffer.read()\nsys.exit(1)\n')
        with self.assertRaisesRegex(ValueError, 'failed'):
            transport(b'hello')
        with self.assertRaises(ValueError):
            ssh_transport('-oProxyCommand=bad', self.root, self.root)

    def test_filesystem_policy_rejects_shared_directory(self):
        from authority_host_policy import enforce_filesystem
        with self.assertRaisesRegex(ValueError, 'dedicated'):
            enforce_filesystem(self.local)

    def test_real_storage_full_and_recovery(self):
        db = sqlite3.connect(self.local / 'capacity.sqlite')
        try:
            db.execute('PRAGMA page_size=4096')
            db.execute('PRAGMA max_page_count=4')
            db.execute('CREATE TABLE payload (value BLOB)')
            db.commit()
            with self.assertRaises(sqlite3.OperationalError) as failure:
                db.execute('INSERT INTO payload VALUES (zeroblob(65536))')
            self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
            db.rollback()
            db.execute('INSERT INTO payload VALUES (?)', (b'ok',))
            db.commit()
            self.assertEqual(db.execute('SELECT value FROM payload').fetchall(), [(b'ok',)])
        finally:
            db.close()
        with open('/dev/full', 'wb', buffering=0) as full:
            with self.assertRaises(OSError) as failure:
                full.write(b'x')
        self.assertEqual(failure.exception.errno, errno.ENOSPC)


def worker():
    cfg = json.loads(Path(sys.argv[2]).read_bytes())
    witness = Witness(cfg['db'], Path(cfg['trust']).read_bytes(), cfg['genesis'], cfg['head'],
                      cfg['private'], bytes.fromhex(cfg['public']),
                      witness_epochs=[(g, d, bytes.fromhex(k)) for g, d, k in cfg['epochs']]
                      if 'epochs' in cfg else None)
    print('READY', flush=True)
    response = witness.handle(sys.stdin.buffer.read())
    if sys.argv[3] == '1':
        os._exit(73)
    sys.stdout.buffer.write(response)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--worker':
        worker()
    else:
        unittest.main()
