"""Offline checkpoint vault. Restore requires a fresh independently pinned witness anchor."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import stat
import tempfile

from authority_protected_storage import MAX_DATABASE, protected_file, storage_lock, validate_database
from authority_witness import anchor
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
    with os.fdopen(fd, 'wb') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def private_dir(path):
    path = Path(path)
    s = path.lstat()
    if (not path.is_absolute() or path.resolve() != path or not stat.S_ISDIR(s.st_mode)
            or s.st_uid != os.getuid() or s.st_mode & 0o077):
        raise ValueError("private vault directory required")
    return path


@contextmanager
def vault_lock(vault):
    path = private_dir(vault)
    fd = os.open(path / '.vault.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077 or s.st_nlink != 1:
            raise ValueError("invalid vault lease")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield path
    finally:
        os.close(fd)


def checked_anchor(frame, frame_pin, witness_key, registry):
    if sha(frame) != pin(frame_pin):
        raise ValueError("independent anchor pin mismatch")
    return anchor(frame, witness_key, registry)


def historical_anchor(frame, public, registry, epochs):
    """Verify archived anchors against independently validated witness key epochs."""
    if epochs is None:
        return anchor(frame, public, registry)
    if not epochs or epochs[-1][2] != public:
        raise ValueError('invalid witness epochs')
    message = decode(bytes.fromhex(decode(frame)['message']))
    generation = message['generation']
    if type(generation) is not int:
        raise ValueError('invalid anchor generation')
    for i, (start, digest, key) in enumerate(epochs):
        end = epochs[i + 1] if i + 1 < len(epochs) else None
        if generation < start or (end and generation > end[0]):
            continue
        if generation == start and message['digest'] != digest:
            continue
        if end and generation == end[0] and message['digest'] != end[1]:
            continue
        try:
            return anchor(frame, key, registry)
        except ValueError:
            continue
    raise ValueError('historical witness anchor rejected')


def verify_backup(vault, identity, registry, receipt_key, epochs, witness_key, *, witness_epochs=None):
    folder = private_dir(Path(vault) / pin(identity))
    manifest = protected_file(folder / 'manifest.json', os.getuid(), 16384)
    if sha(manifest) != identity:
        raise ValueError("backup identity mismatch")
    m = decode(manifest)
    if set(m) != {'registryID', 'generation', 'digest', 'databaseSHA256', 'anchorSHA256'} or m['registryID'] != registry:
        raise ValueError("invalid backup manifest")
    frame = protected_file(folder / 'anchor.json', os.getuid(), 16384)
    if sha(frame) != m['anchorSHA256']:
        raise ValueError("backup anchor mismatch")
    state = historical_anchor(frame, witness_key, registry, witness_epochs)
    if state != dict(digest=m['digest'], generation=m['generation']):
        raise ValueError("backup state mismatch")
    raw = protected_file(folder / 'checkpoint.sqlite', os.getuid(), MAX_DATABASE)
    if sha(raw) != m['databaseSHA256']:
        raise ValueError("backup database digest mismatch")
    validate_database(folder / 'checkpoint.sqlite', registry, state, receipt_key, epochs)
    return state, raw


def backup(database, vault, frame, frame_pin, witness_key, registry, receipt_key, epochs,
           *, max_backups=8, max_bytes=256 << 20, witness_epochs=None):
    state = checked_anchor(frame, frame_pin, witness_key, registry)
    if max_backups < 2 or max_bytes < 1:
        raise ValueError("invalid vault capacity")
    with storage_lock(database):
        if any(Path(str(database) + x).exists() for x in ('-journal', '-wal', '-shm')):
            raise ValueError("checkpoint sidecar requires recovery")
        raw = protected_file(database, os.getuid(), MAX_DATABASE)
        validate_database(database, registry, state, receipt_key, epochs)
        manifest = canonical(dict(registryID=registry, **state, databaseSHA256=sha(raw), anchorSHA256=sha(frame)))
        identity = sha(manifest)
        with vault_lock(vault) as root:
            existing = [p for p in root.iterdir() if not p.name.startswith('.')]
            if (root / identity).exists():
                verify_backup(root, identity, registry, receipt_key, epochs, witness_key, witness_epochs=witness_epochs)
                return identity
            # Unknown or interrupted staging entries consume capacity until explicitly reviewed.
            used = sum(p.stat().st_size for p in root.rglob('*') if p.is_file() and not p.is_symlink())
            if len(existing) >= max_backups or used + len(raw) + len(frame) + len(manifest) > max_bytes:
                raise ValueError("vault capacity exhausted; explicit retention review required")
            stage = Path(tempfile.mkdtemp(prefix='.pending-', dir=root))
            try:
                write_file(stage / 'checkpoint.sqlite', raw)
                write_file(stage / 'anchor.json', frame)
                write_file(stage / 'manifest.json', manifest)
                sync_dir(stage)
                os.rename(stage, root / identity)
                sync_dir(root)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
    return identity


def retire_backups(vault, keep, registry, receipt_key, epochs, witness_key, *, minimum=2, witness_epochs=None):
    """Explicit retention only. Verify all objects before deleting any."""
    keep = set(map(pin, keep))
    if minimum < 2 or len(keep) < minimum:
        raise ValueError("minimum independent recovery copies required")
    with vault_lock(vault) as root:
        entries = {p.name for p in root.iterdir() if not p.name.startswith('.')}
        if not keep <= entries:
            raise ValueError("retained backup missing")
        for identity in entries:
            verify_backup(root, identity, registry, receipt_key, epochs, witness_key, witness_epochs=witness_epochs)
        for identity in sorted(entries - keep):
            source = root / identity
            trash = root / ('.retired-' + identity)
            if trash.exists():
                raise ValueError("retirement requires operator recovery")
            os.rename(source, trash)
            sync_dir(root)
            shutil.rmtree(trash)
            sync_dir(root)


def restore(database, vault, identity, frame, frame_pin, witness_key, registry, receipt_key, epochs, *, witness_epochs=None):
    """Offline restore only to the exact latest independently verified checkpoint."""
    state = checked_anchor(frame, frame_pin, witness_key, registry)
    with vault_lock(vault) as root:
        saved, raw = verify_backup(root, identity, registry, receipt_key, epochs, witness_key, witness_epochs=witness_epochs)
        if saved != state:
            raise ValueError("backup is stale relative to witness")
        database = Path(database)
        parent = private_dir(database.parent)
        with storage_lock(database):
            if any(Path(str(database) + x).exists() for x in ('-journal', '-wal', '-shm')):
                raise ValueError("checkpoint sidecar requires operator recovery")
            fd, temp = tempfile.mkstemp(dir=parent)
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                validate_database(temp, registry, state, receipt_key, epochs)
                os.replace(temp, database)
                sync_dir(parent)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)


BUNDLE_MAGIC = b'TUNNEL-L7-VAULT-1\n'


def export_bundle(vault, identity, destination, registry, receipt_key, epochs, witness_key, *, witness_epochs=None):
    """Export a verified backup for transfer through an independently secured channel."""
    import struct
    with vault_lock(vault) as root:
        _, database = verify_backup(root, identity, registry, receipt_key, epochs, witness_key, witness_epochs=witness_epochs)
        folder = root / pin(identity)
        manifest = protected_file(folder / 'manifest.json', os.getuid(), 16384)
        frame = protected_file(folder / 'anchor.json', os.getuid(), 16384)
        raw = BUNDLE_MAGIC + struct.pack('>III', len(manifest), len(frame), len(database)) + manifest + frame + database
        write_file(destination, raw)
        sync_dir(Path(destination).parent)


def import_bundle(bundle, vault, expected_identity, registry, receipt_key, epochs, witness_key,
                  *, max_backups=8, max_bytes=256 << 20, witness_epochs=None):
    """Import untrusted transferred bytes; a fresh witness anchor is still required for restore."""
    import struct
    raw = protected_file(bundle, os.getuid(), MAX_DATABASE + 32768 + len(BUNDLE_MAGIC) + 12)
    start = len(BUNDLE_MAGIC)
    if not raw.startswith(BUNDLE_MAGIC) or len(raw) < start + 12:
        raise ValueError("invalid backup bundle")
    a, b, c = struct.unpack('>III', raw[start:start + 12])
    start += 12
    if a > 16384 or b > 16384 or c > MAX_DATABASE or len(raw) != start + a + b + c:
        raise ValueError("invalid backup bundle lengths")
    manifest, frame, database = raw[start:start+a], raw[start+a:start+a+b], raw[start+a+b:]
    if sha(manifest) != pin(expected_identity):
        raise ValueError("bundle identity mismatch")
    with vault_lock(vault) as root:
        target = root / expected_identity
        already_present = target.exists()
        if already_present:
            verify_backup(root, expected_identity, registry, receipt_key, epochs, witness_key, witness_epochs=witness_epochs)
        entries = [p for p in root.iterdir() if not p.name.startswith('.')]
        used = sum(p.stat().st_size for p in root.rglob('*') if p.is_file() and not p.is_symlink())
        if max_backups < 2 or (not already_present and len(entries) >= max_backups) or used + a + b + c > max_bytes:
            raise ValueError("vault capacity exhausted")
        stage = Path(tempfile.mkdtemp(prefix='.pending-', dir=root))
        try:
            write_file(stage / 'manifest.json', manifest)
            write_file(stage / 'anchor.json', frame)
            write_file(stage / 'checkpoint.sqlite', database)
            # Verify in an isolated directory bearing the content identity.
            verify_root = Path(tempfile.mkdtemp(prefix='.verify-', dir=root))
            try:
                os.rename(stage, verify_root / expected_identity)
                verify_backup(verify_root, expected_identity, registry, receipt_key, epochs, witness_key, witness_epochs=witness_epochs)
                sync_dir(verify_root / expected_identity)
                if not already_present:
                    os.rename(verify_root / expected_identity, target)
                    sync_dir(root)
            finally:
                shutil.rmtree(verify_root)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    return expected_identity
