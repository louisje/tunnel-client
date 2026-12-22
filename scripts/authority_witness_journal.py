"""Crash-recoverable witness generation selection on a private local filesystem.

The independently pinned genesis and recovery keys remain the trust root.
Callers must validate signed transitions against the live checkpoint under the
same lease used by request handling. The active pointer is the commit point.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat

from rollback_authority import decode, pin, sha
from source_provenance import canonical


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_file(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())


def read_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as src:
        st = os.fstat(src.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or st.st_mode & 0o077 or st.st_nlink != 1 or st.st_size > 65536):
            raise ValueError('invalid witness journal file')
        return src.read(65537)


class WitnessJournal:
    def __init__(self, root):
        self.root = Path(root)
        st = self.root.lstat()
        if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
                or st.st_mode & 0o077):
            raise ValueError('private witness journal directory required')

    @contextmanager
    def lease(self):
        fd = os.open(self.root / 'lease', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                    or st.st_mode & 0o077 or st.st_nlink != 1):
                raise ValueError('invalid witness lease')
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def replace(self, name, raw):
        tmp = self.root / (name + '.tmp')
        if tmp.exists():
            tmp.unlink()
        write_file(tmp, raw)
        os.replace(tmp, self.root / name)
        sync_dir(self.root)

    def active(self):
        return pin(decode(read_file(self.root / 'active'))['generation'])

    def material(self, identity):
        path = self.root / ('generation-' + pin(identity))
        record = read_file(path / 'trust')
        if sha(record) != identity:
            raise ValueError('witness generation digest mismatch')
        return record, path / 'private.pem'

    def stage(self, trust, private):
        identity = sha(trust)
        path = self.root / ('generation-' + identity)
        if path.exists():
            if read_file(path / 'trust') != trust:
                raise ValueError('conflicting staged generation')
            if not (path / 'private.pem').exists():
                write_file(path / 'private.pem', private)
                sync_dir(path)
            elif read_file(path / 'private.pem') != private:
                raise ValueError('conflicting staged generation')
        else:
            # A partially written directory is never selected by active.
            tmp = self.root / ('stage-' + identity)
            if tmp.exists():
                for name in ('trust', 'private.pem'):
                    p = tmp / name
                    if p.exists():
                        p.unlink()
                tmp.rmdir()
            tmp.mkdir(mode=0o700)
            write_file(tmp / 'trust', trust)
            write_file(tmp / 'private.pem', private)
            sync_dir(tmp)
            os.rename(tmp, path)
            sync_dir(self.root)
        return identity

    def initialize(self, trust, private):
        with self.lease():
            if (self.root / 'active').exists():
                raise ValueError('witness already initialized')
            identity = self.stage(trust, private)
            self.replace('active', canonical(dict(generation=identity)))

    def recover_locked(self, validate, fault=lambda _: None):
        journal = self.root / 'pending'
        if not journal.exists():
            active = self.active()
            # A crash before the pending record can leave an unselected key.
            # Preserve its public record, and erase the unused private material.
            for path in self.root.glob('generation-*'):
                identity = pin(path.name[len('generation-'):])
                if identity != active:
                    private = path / 'private.pem'
                    if private.exists():
                        read_file(private)
                        private.unlink()
                        sync_dir(path)
            return active
        entry = decode(read_file(journal))
        if set(entry) != {'old', 'new'}:
            raise ValueError('invalid witness transition journal')
        old, new = pin(entry['old']), pin(entry['new'])
        current = self.active()
        if old == new or current not in (old, new):
            raise ValueError('witness generation conflict')
        old_trust, _ = self.material(old)
        new_trust, new_private = self.material(new)
        validate(old_trust, new_trust, new_private)
        if current == old:
            self.replace('active', canonical(dict(generation=new)))
        fault('committed')
        # Retired keys are never selected again. Remove the old private key.
        old_private = self.root / ('generation-' + old) / 'private.pem'
        if old_private.exists():
            old_private.unlink()
            sync_dir(old_private.parent)
        fault('retired')
        journal.unlink()
        sync_dir(self.root)
        return new

    def rotate(self, expected, trust, private, validate, fault=lambda _: None):
        with self.lease():
            current = self.recover_locked(validate)
            if current != pin(expected):
                raise ValueError('witness rotation CAS rejected')
            old_trust, _ = self.material(current)
            identity = sha(trust)
            if identity == current:
                raise ValueError('unchanged witness generation')
            new_private = self.root / ('generation-' + identity) / 'private.pem'
            self.stage(trust, private)
            validate(old_trust, trust, new_private)
            fault('staged')
            self.replace('pending', canonical(dict(old=current, new=identity)))
            fault('prepared')
            return self.recover_locked(validate, fault)


def public_key(path):
    import subprocess
    der = subprocess.run(['/usr/bin/openssl', 'pkey', '-in', str(path), '-pubout',
                          '-outform', 'DER'], check=True, capture_output=True).stdout
    if len(der) != 44 or not der.startswith(bytes.fromhex('302a300506032b6570032100')):
        raise ValueError('Ed25519 private key required')
    return der[-32:]


def rotation_validator(registry, genesis_pin, recovery, forbidden, database):
    from contextlib import closing
    import sqlite3
    from authority_protected_storage import validate_database
    from authority_witness_rotation import validate_record
    def validate(old, new, private):
        old_public, old_epochs = validate_record(old, genesis_pin, sha(old), registry, recovery, forbidden)
        new_public, epochs = validate_record(new, genesis_pin, sha(new), registry, recovery, forbidden)
        before, after = decode(old), decode(new)
        if (after['rotations'][:-1] != before['rotations'] or len(after['rotations']) != len(before['rotations']) + 1
                or public_key(private) != new_public):
            raise ValueError('invalid witness generation extension')
        with closing(sqlite3.connect(Path(database).as_uri() + '?mode=ro', uri=True)) as db:
            row = db.execute('SELECT digest,generation,retired FROM state WHERE id=?', (registry,)).fetchone()
        if not row or row[2] or epochs[-1][:2] != (row[1], row[0]):
            raise ValueError('witness checkpoint changed')
        validate_database(database, registry, dict(digest=row[0], generation=row[1]), old_public, old_epochs)
    return validate
