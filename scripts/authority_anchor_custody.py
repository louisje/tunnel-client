"""Root-custodied latest witness anchor, with durable compare-and-swap.

The caller holds the witness generation lease while validating and publishing.
The root custodian and its storage must be administered independently.
"""
import fcntl
import os
from pathlib import Path
import stat
import tempfile

from authority_backup_vault import historical_anchor, sync_dir
from authority_protected_storage import protected_ancestors, protected_file, validate_database
from authority_witness import anchor
from rollback_authority import ZERO, pin, sha

EMPTY = ZERO


def update_anchor(path, expected, frame, public, registry, epochs, database):
    if os.geteuid() != 0:
        raise ValueError('independent root custodian required')
    path = Path(path)
    parent = path.parent
    protected_ancestors(parent, 0)
    st = parent.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
        raise ValueError('protected anchor directory required')
    fd = os.open(parent / '.anchor.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077 or st.st_nlink != 1:
            raise ValueError('invalid anchor lease')
        fcntl.flock(fd, fcntl.LOCK_EX)
        previous = protected_file(path, 0, 16384) if path.exists() else None
        if pin(expected) != (sha(previous) if previous is not None else EMPTY):
            raise ValueError('anchor custody CAS rejected')
        current = anchor(frame, public, registry)
        minimum = historical_anchor(previous, public, registry, epochs) if previous is not None else None
        if previous is None and current != dict(digest=ZERO, generation=0):
            raise ValueError('genesis anchor required')
        validate_database(database, registry, current, public, epochs, minimum_anchor=minimum)
        out, temp = tempfile.mkstemp(prefix='.anchor-', dir=parent)
        try:
            with os.fdopen(out, 'wb') as stream:
                stream.write(frame)
                stream.flush()
                os.fchmod(stream.fileno(), 0o644)
                os.fsync(stream.fileno())
            os.replace(temp, path)
            sync_dir(parent)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return sha(frame)
    finally:
        os.close(fd)
